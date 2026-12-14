"""Tenant isolation (ADR-0032, phase A1).

On both databases: another tenant's ids answer 404 through the API, a session without a tenant fails closed, every
unique constraint is scoped, and the migration's table list matches the models.

On PostgreSQL only (IAKARE_TEST_DATABASE_URL): row-level security, checked as a non-owner application role, both
through the whole API (create, upload, ingest in the worker, ask, evaluate) and with direct SQL.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from iakare_api import dbadmin
from iakare_api.config import Settings
from iakare_api.db import Database, TenantContextMissing, make_engine
from iakare_api.main import create_app
from iakare_api.models import Base
from iakare_api.runtime.worker import Worker
from iakare_api.tenancy import TENANT_TABLES
from iakare_runtime.vector import QdrantIndex
from tests.integration.loopback import LOOPBACK
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE, _ask, _stack, _upload
from tests.runtime.fakes import FakeProvider

VERSIONS = Path(__file__).resolve().parents[2] / "apps/api/iakare_api/migrations/versions"
# Migrations that put tables under row-level security: 0010 (A1), 0011 (memberships, A2).
RLS_MIGRATIONS = (
    "0010_tenancy_rls.py",
    "0011_users_memberships.py",
    "0013_customer_facts.py",
    "0014_run_rollups.py",
    "0016_cost_budgets.py",
    "0019_eval_transcripts.py",
)
APP_ROLE, APP_PASSWORD = "iakare_app_test", "app-role-test-password"
# Unique constraints without tenant_id are allowed only on ids the platform generates (random UUIDs or keys built
# from them), which a user cannot choose to probe another tenant's rows (ADR-0032, covert channels).
GENERATED = {"stack_id", "kb_id", "run_id", "plan_id", "kb_key", "idempotency_key", "id", "document_id"}
pg_only = pytest.mark.skipif(not os.environ.get("IAKARE_TEST_DATABASE_URL"), reason="PostgreSQL row-level security")


def _app(url: str, key: str, qdrant: AsyncQdrantClient, tenant: str = "local") -> tuple[TestClient, Any]:
    app = create_app(Settings(database_url=url, tenant_id=tenant, secrets_master_key=key, worker_enabled=False))
    provider = FakeProvider()
    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: provider
    app.state.runtime.index_factory = lambda: QdrantIndex("", client=qdrant)
    worker = Worker(app.state.db, app.state.runtime, app.state.registry)
    return TestClient(app, client=LOOPBACK), lambda: asyncio.run(worker.run_until_idle())


def _tenant_a_data(client: TestClient, drain: Any) -> dict[str, str]:
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)
    doc = _upload(client, sid, "policy.txt", b"Refunds are processed within 5 business days.").json()["id"]
    assert drain() == 1
    answer = _ask(client, sid, "How long do refunds take?")
    assert answer.status_code == 200, answer.text
    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets",
        params={"name": "golden", "format": "jsonl"},
        content=b'{"id": "c1", "turns": [{"user": "How long do refunds take?", "expect": {"minCitations": 1}}]}\n',
    )
    assert ds.status_code == 201, ds.text
    return {"stack": sid, "doc": doc, "run": answer.json()["runId"], "dataset": ds.json()["id"]}


def test_another_tenant_sees_nothing_through_the_api(db_url):
    key, qdrant = Fernet.generate_key().decode(), AsyncQdrantClient(location=":memory:")
    a, drain = _app(db_url, key, qdrant, "acme")
    ids = _tenant_a_data(a, drain)
    b, _ = _app(db_url, key, qdrant, "globex")
    sid = ids["stack"]
    assert b.get("/api/v1/projects").json() == [] and b.get("/api/v1/secrets").json()["items"] == []
    for path in (
        f"/api/v1/stacks/{sid}",
        f"/api/v1/stacks/{sid}/knowledge",
        f"/api/v1/stacks/{sid}/runs",
        f"/api/v1/stacks/{sid}/runs/{ids['run']}",
        f"/api/v1/stacks/{sid}/eval/datasets/{ids['dataset']}",
        f"/api/v1/stacks/{sid}/release",
    ):
        assert b.get(path).status_code == 404, path
    assert b.delete(f"/api/v1/stacks/{sid}/knowledge/documents/{ids['doc']}").status_code == 404
    assert b.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "refunds?"}).status_code == 404
    assert a.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]["id"] == ids["doc"]  # still there for A
    for c in (a, b):
        c.app.state.db.engine.dispose()  # type: ignore[attr-defined]


def test_a_session_without_a_tenant_fails_closed(db_url):
    db = Database(db_url)
    with pytest.raises(TenantContextMissing), db.session_factory() as s:
        s.execute(text("SELECT 1"))
    with pytest.raises(TenantContextMissing), db.tenant(""):
        pass
    with db.tenant("acme") as s:
        assert s.execute(text("SELECT 1")).scalar_one() == 1
    db.engine.dispose()


def test_the_migration_covers_every_tenant_table_and_unique_constraints_are_scoped():
    covered: list[str] = []
    for name in RLS_MIGRATIONS:
        spec = importlib.util.spec_from_file_location(name[:4], VERSIONS / name)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        covered += module.TENANT_TABLES
    assert tuple(sorted(covered)) == TENANT_TABLES
    unscoped = []
    for table in Base.metadata.sorted_tables:
        if table.name == "users":  # no tenant and no row-level security: (issuer, subject) is the identity itself
            continue
        uniques = [set(c.columns.keys()) for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"]
        uniques += [{c.name} for c in table.columns if c.unique]
        for cols in uniques:
            if "tenant_id" not in cols and not cols & GENERATED:
                unscoped.append(f"{table.name}{sorted(cols)}")
    assert unscoped == []


# --- PostgreSQL row-level security, as a role that does not own the tables -------------------------------------------


@pytest.fixture
def app_role_url(db_url):
    engine = make_engine(db_url)
    with engine.begin() as conn:
        dbadmin.grant_app_role(conn, APP_ROLE, APP_PASSWORD)
    engine.dispose()
    user = db_url.split("://", 1)[1].split("@", 1)[0]
    yield db_url.replace(f"{user}@", f"{APP_ROLE}:{APP_PASSWORD}@", 1)


@pg_only
def test_the_whole_flow_runs_under_row_level_security(app_role_url, db_url):
    key, qdrant = Fernet.generate_key().decode(), AsyncQdrantClient(location=":memory:")
    a, drain = _app(app_role_url, key, qdrant, "acme")
    ids = _tenant_a_data(a, drain)  # ingest in the worker, an answer, a dataset: all under RLS
    run = a.post(f"/api/v1/stacks/{ids['stack']}/eval/runs", json={"datasetId": ids["dataset"], "targets": [{}]})
    assert run.status_code in (200, 201, 202), run.text
    assert drain() == 1
    report = a.get(f"/api/v1/stacks/{ids['stack']}/eval/runs/{run.json()['id']}").json()
    assert report["status"] == "succeeded", report
    b, _ = _app(app_role_url, key, qdrant, "globex")
    assert b.get(f"/api/v1/stacks/{ids['stack']}").status_code == 404

    doctor = dbadmin.check(make_engine(app_role_url).connect())
    assert doctor.ok and doctor.user == APP_ROLE, doctor
    superuser = dbadmin.check(make_engine(db_url).connect())
    assert any("superuser" in p for p in superuser.problems)
    for c in (a, b):
        c.app.state.db.engine.dispose()  # type: ignore[attr-defined]


@pg_only
def test_direct_sql_as_the_application_role_is_confined(app_role_url, db_url):
    key, qdrant = Fernet.generate_key().decode(), AsyncQdrantClient(location=":memory:")
    owner, drain = _app(db_url, key, qdrant, "acme")
    _tenant_a_data(owner, drain)
    owner.app.state.db.engine.dispose()  # type: ignore[attr-defined]
    engine = make_engine(app_role_url)

    def count(tenant: str | None, scope: str | None, table: str) -> int:
        with engine.begin() as conn:
            if tenant or scope:
                conn.execute(
                    text("SELECT set_config('iakare.tenant_id', :t, true), set_config('iakare.scope', :s, true)"),
                    {"t": tenant or "", "s": scope or ""},
                )
            return int(conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # fixed table names

    for table in TENANT_TABLES:  # nothing of acme is visible without its tenant set, or with another one
        assert count(None, None, table) == 0 and count("globex", None, table) == 0, table
    assert count("acme", None, "stacks") == 1 and count("acme", None, "chunks") >= 1 and count("acme", None, "jobs") == 1
    assert count(None, "worker", "jobs") == 1 and count(None, "worker", "tenants") >= 1
    assert count(None, "worker", "stacks") == 0 and count(None, "worker", "secrets") == 0  # the worker scope is narrow

    with pytest.raises(DBAPIError, match="row-level security"), engine.begin() as conn:  # WITH CHECK: no cross write
        conn.execute(text("SELECT set_config('iakare.tenant_id', 'globex', true)"))
        conn.execute(text("INSERT INTO tenants (id, name, created_at) VALUES ('acme2', 'x', now())"))
    with engine.begin() as conn:  # updates and deletes of another tenant's rows touch nothing
        conn.execute(text("SELECT set_config('iakare.tenant_id', 'globex', true)"))
        assert conn.execute(text("UPDATE stacks SET name = 'taken'")).rowcount == 0
        assert conn.execute(text("DELETE FROM documents")).rowcount == 0
    with pytest.raises(DBAPIError, match="permission denied"), engine.begin() as conn:
        conn.execute(text("TRUNCATE stacks CASCADE"))  # not granted: TRUNCATE ignores row-level security
    engine.dispose()


def test_the_migration_backfills_the_tenant_of_existing_rows(db_url):
    """Data written before 0010 (here: written at head, then the revision taken back) gets its parent's tenant."""
    from alembic import command

    from .conftest import alembic_config

    key, qdrant = Fernet.generate_key().decode(), AsyncQdrantClient(location=":memory:")
    a, drain = _app(db_url, key, qdrant, "acme")
    ids = _tenant_a_data(a, drain)
    run = a.post(f"/api/v1/stacks/{ids['stack']}/eval/runs", json={"datasetId": ids["dataset"], "targets": [{}]})
    assert run.status_code == 202 and drain() == 1
    a.app.state.db.engine.dispose()  # type: ignore[attr-defined]
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0009")
    engine = make_engine(db_url)
    with engine.begin() as conn:  # the deployment tables, as 0009 had them (no tenant column yet on two of them)
        conn.execute(
            text(
                "INSERT INTO deployment_plans (id, tenant_id, stack_id, environment, revision, hash, body, status, created_by,"
                " created_at) VALUES ('p1', 'acme', :s, 'local', 1, 'sha256:x', '{}', 'applied', 'local-user', CURRENT_TIMESTAMP)"
            ),
            {"s": ids["stack"]},
        )
        conn.execute(
            text(
                "INSERT INTO deployment_operations (id, plan_id, stack_id, environment, status, steps, after_revision,"
                " started_by, started_at) VALUES ('o1', 'p1', :s, 'local', 'applied', '[]', 1, 'local-user', CURRENT_TIMESTAMP)"
            ),
            {"s": ids["stack"]},
        )
        conn.execute(
            text(
                "INSERT INTO releases (id, stack_id, environment, revision, plan_id, operation_id, status, updated_at)"
                " VALUES ('r1', :s, 'local', 1, 'p1', 'o1', 'applied', CURRENT_TIMESTAMP)"
            ),
            {"s": ids["stack"]},
        )
    command.upgrade(cfg, "head")
    with engine.begin() as conn:
        tenants = {r[0] for r in conn.execute(text("SELECT id FROM tenants"))}
        assert tenants == {"acme"}
        for table in ("index_versions", "document_blobs", "chunks", "eval_results", "deployment_operations", "releases"):
            values = {r[0] for r in conn.execute(text(f"SELECT tenant_id FROM {table}"))}  # fixed table names
            assert values == {"acme"}, (table, values)
    engine.dispose()
