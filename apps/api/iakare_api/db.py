from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, sessionmaker


def make_engine(url: str, busy_timeout_s: float = 30.0) -> Engine:
    if url.startswith("sqlite"):
        path = url.split("///", 1)[-1]
        on_disk = bool(path) and path != ":memory:"
        if on_disk:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # Writers wait for each other (busy timeout) instead of failing at once.
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": busy_timeout_s})

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            if on_disk:
                # WAL: a commit never waits for readers. In the default journal, a writer waiting for the lock kept
                # its read lock and blocked the other writer's commit until a timeout (request vs online scorer).
                cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        return engine
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


TENANT_KEY = "tenant_id"
SCOPE_KEY = "scope"
WORKER_SCOPE = "worker"
AUTH_SCOPE = "auth"
ACTOR_KEY, VIA_KEY = "actor", "via"


class TenantContextMissing(RuntimeError):
    """A transaction began without a tenant or a scope (ADR-0032): fail closed instead of reading everything."""


def _set_context(session: Session, _transaction: object, connection: Connection) -> None:
    """Every transaction carries its tenant. On PostgreSQL the row-level security policies read it; `is_local` limits
    it to this transaction, so a pooled connection never carries one request's tenant into the next one."""
    tenant, scope = session.info.get(TENANT_KEY), session.info.get(SCOPE_KEY)
    if not tenant and not scope:
        raise TenantContextMissing("a database session needs a tenant (Database.tenant) or a scope (Database.worker)")
    if connection.dialect.name == "postgresql":
        connection.execute(
            text("SELECT set_config('iakare.tenant_id', :tenant, true), set_config('iakare.scope', :scope, true)"),
            {"tenant": tenant or "", "scope": scope or ""},
        )


def release(session: Session) -> None:
    """End the session's transaction, so its connection goes back to the pool before a network call (a model, an
    embedding, a tool). Loaded objects stay usable: sessions are made with `expire_on_commit=False`. A run used to hold
    its connection for its whole length, and the pool's size became the limit on simultaneous conversations."""
    if session.in_transaction():
        session.commit()


class Database:
    def __init__(self, url: str, busy_timeout_s: float = 30.0) -> None:
        self.engine = make_engine(url, busy_timeout_s)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        event.listen(self.session_factory, "after_begin", _set_context)

    @contextmanager
    def tenant(self, tenant_id: str, actor: str | None = None, via: str | None = None) -> Iterator[Session]:
        """A session whose transactions see only this tenant's rows (PostgreSQL) and are tagged with it. The actor and
        how it was authenticated go to the audit events written through it (ADR-0032)."""
        if not tenant_id:
            raise TenantContextMissing("empty tenant id")
        info: dict[str, str] = {TENANT_KEY: tenant_id}
        if actor:
            info |= {ACTOR_KEY: actor, VIA_KEY: via or "local"}
        with self.session_factory(info=info) as s:
            yield s

    @contextmanager
    def worker(self) -> Iterator[Session]:
        """The worker's scope: claim jobs and list tenants, nothing else (policies on `jobs` and `tenants` only)."""
        with self.session_factory(info={SCOPE_KEY: WORKER_SCOPE}) as s:
            yield s

    @contextmanager
    def auth(self) -> Iterator[Session]:
        """Before a request knows its tenant: its user (no tenant) and that user's memberships, read only."""
        with self.session_factory(info={SCOPE_KEY: AUTH_SCOPE}) as s:
            yield s

    def session(self, tenant_id: str) -> Iterator[Session]:
        """FastAPI dependency form of `tenant`."""
        with self.tenant(tenant_id) as s:
            yield s
