"""In-process job worker over the jobs table (ADR-0011): conditional-update claim, bounded retries with backoff.

Single node by design in M2: one worker task per API process. Claims are conditional updates, so two processes would
not run the same job twice, but there is no fairness or sharding (KNOWN_ISSUES).

Tenants (ADR-0032): the claim runs in the worker scope, which may read and update `jobs` and read `tenants` only; the
job then runs in a session of its own tenant, like a request.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from iakare_api.db import Database
from iakare_api.models import Job, Tenant, utcnow
from iakare_api.runtime import evaluation, knowledge, sessions
from iakare_api.runtime.deps import RuntimeDeps
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime.errors import RuntimeFailure

log = logging.getLogger("iakare.worker")

Handler = Callable[[Session, RuntimeDeps, Registry, dict[str, Any]], Awaitable[None]]
HANDLERS: dict[str, Handler] = {"ingest": knowledge.run_ingest, "reindex": knowledge.run_reindex, "eval": evaluation.run_eval}
BACKOFF_S = (5, 30, 120)
PURGE_EVERY_S = 3600


class Worker:
    def __init__(self, db: Database, deps: RuntimeDeps, registry: Registry) -> None:
        self.db = db
        self.deps = deps
        self.registry = registry
        self._stop = asyncio.Event()

    def _claim(self, session: Session) -> Job | None:
        now = utcnow()
        stale = now - timedelta(seconds=self.deps.settings.job_lease_seconds)
        candidates = session.scalars(
            select(Job.id)
            .where(or_(Job.status == "queued", (Job.status == "running") & (Job.locked_at < stale)), Job.run_after <= now)
            .order_by(Job.created_at)
            .limit(5)
        ).all()
        for job_id in candidates:
            claimed = session.execute(
                update(Job)
                .where(Job.id == job_id, or_(Job.status == "queued", (Job.status == "running") & (Job.locked_at < stale)))
                .values(status="running", locked_at=now, attempts=Job.attempts + 1, updated_at=now)
            )
            session.commit()
            if claimed.rowcount == 1:  # type: ignore[attr-defined]
                return session.get(Job, job_id)
        return None

    async def run_once(self) -> bool:
        """Process at most one job. Returns True if a job was processed."""
        with self.db.worker() as claim:
            job = self._claim(claim)
            if job is None:
                return False
            job_id, tenant, kind, payload = job.id, job.tenant_id, job.kind, dict(job.payload)
            attempts, max_attempts = job.attempts, job.max_attempts
        with self.db.tenant(tenant) as session:
            handler = HANDLERS.get(kind)
            error: str | None = None
            retryable = False
            try:
                if handler is None:
                    raise RuntimeFailure(ErrorCode.unsupported, f"unknown job kind {kind}", retryable=False)
                await handler(session, self.deps, self.registry, payload)
            except RuntimeFailure as exc:
                error, retryable = f"{exc.code.value}: {exc.message}", exc.retryable
            except Exception:
                log.exception("job failed job=%s kind=%s", job_id, kind)
                error, retryable = "internal: unexpected error (see server log)", True
            session.rollback()
            row = session.get(Job, job_id)
            if row is None:
                return True
            now = utcnow()
            if error is None:
                row.status, row.last_error, row.locked_at = "succeeded", None, None
            elif retryable and attempts < max_attempts:
                row.status, row.last_error, row.locked_at = "queued", error[:500], None
                row.run_after = now + timedelta(seconds=BACKOFF_S[min(attempts - 1, len(BACKOFF_S) - 1)])
                log.warning("job retry job=%s kind=%s attempt=%d error=%s", job_id, kind, attempts, error)
                if kind == "ingest":
                    knowledge.mark_document(session, payload, "queued", f"retrying after: {error}")
            else:
                row.status, row.last_error, row.locked_at = "failed", error[:500], None
                log.warning("job failed job=%s kind=%s attempts=%d error=%s", job_id, kind, attempts, error)
                if kind == "ingest":
                    knowledge.mark_document(session, payload, "failed", error)
            row.updated_at = now
            session.commit()
            return True

    async def run_until_idle(self, limit: int = 100) -> int:
        n = 0
        while n < limit and await self.run_once():
            n += 1
        return n

    def purge_sessions(self) -> dict[str, int]:
        """Retention for conversations (BACKLOG M3-18): the memory TTL only filters reads; this deletes the rows.
        One transaction per tenant, in that tenant's context."""
        with self.db.worker() as s:
            tenants = list(s.scalars(select(Tenant.id)))
        counts = {"turns": 0, "values": 0, "actions": 0}
        for tenant in tenants:
            with self.db.tenant(tenant) as session:
                done = sessions.purge(session, tenant, retention=timedelta(hours=self.deps.settings.session_retention_hours))
            counts = {k: counts[k] + done[k] for k in counts}
        if any(counts.values()):
            log.info("session retention purge deleted %s", counts)
        return counts

    async def loop(self) -> None:
        poll = self.deps.settings.worker_poll_seconds
        next_purge = 0.0
        while not self._stop.is_set():
            now = asyncio.get_running_loop().time()
            if now >= next_purge:
                next_purge = now + PURGE_EVERY_S
                try:
                    self.purge_sessions()
                except Exception:
                    log.exception("session retention purge failed")
            try:
                busy = await self.run_once()
            except Exception:
                log.exception("worker iteration failed")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=poll)

    def stop(self) -> None:
        self._stop.set()
