"""In-process job worker over the jobs table (ADR-0011): conditional-update claim, bounded retries with backoff.

Lanes (ADR-0042): each worker claims only the job kinds of its lane (by default ingestion and re-indexing in one lane
with two loops, evaluations in another), so a bulk upload does not queue evaluations behind it. Claims are conditional
updates, so several loops and processes never run the same job twice. `python -m iakare_api.worker` runs the lanes
in a process of their own, with the API started with `IAKARE_WORKER_ENABLED=false`.

Tenants (ADR-0032): the claim runs in the worker scope, which may read and update `jobs` and read `tenants` only; the
job then runs in a session of its own tenant, like a request.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from iakare_api import app_keys, browser_login, idempotency
from iakare_api.db import Database
from iakare_api.models import Job, Tenant, utcnow
from iakare_api.runtime import evaluation, facts, knowledge, sessions, transcripts
from iakare_api.runtime.deps import RuntimeDeps
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime.errors import RuntimeFailure

log = logging.getLogger("iakare.worker")

Handler = Callable[[Session, RuntimeDeps, Registry, dict[str, Any]], Awaitable[None]]
HANDLERS: dict[str, Handler] = {"ingest": knowledge.run_ingest, "reindex": knowledge.run_reindex, "eval": evaluation.run_eval}
BACKOFF_S = (5, 30, 120)
PURGE_EVERY_S = 3600


@dataclass(frozen=True)
class Lane:
    kinds: frozenset[str]
    concurrency: int


def parse_lanes(spec: str) -> list[Lane]:
    """`ingest,reindex:2;eval:1` → lanes. Every handled job kind must be in exactly one lane."""
    lanes: list[Lane] = []
    for part in (p.strip() for p in spec.split(";") if p.strip()):
        kinds_part, _, n = part.partition(":")
        kinds = frozenset(k.strip() for k in kinds_part.split(",") if k.strip())
        unknown = kinds - set(HANDLERS)
        if not kinds or unknown:
            raise ValueError(f"worker lane {part!r}: unknown job kinds {sorted(unknown)}; known: {sorted(HANDLERS)}")
        concurrency = int(n or 1)
        if not 1 <= concurrency <= 16:
            raise ValueError(f"worker lane {part!r}: concurrency must be 1-16")
        lanes.append(Lane(kinds, concurrency))
    seen = [k for lane in lanes for k in lane.kinds]
    if len(seen) != len(set(seen)) or set(seen) != set(HANDLERS):
        raise ValueError(f"worker lanes must list every job kind exactly once: {sorted(HANDLERS)}")
    return lanes


class Worker:
    def __init__(
        self, db: Database, deps: RuntimeDeps, registry: Registry, kinds: frozenset[str] | None = None, *, purge: bool = True
    ) -> None:
        self.db = db
        self.deps = deps
        self.registry = registry
        self.kinds = kinds  # None: every kind (tests, single loop)
        self.purge = purge  # one loop per process runs the retention purge
        self._stop = asyncio.Event()

    def _claim(self, session: Session) -> Job | None:
        now = utcnow()
        stale = now - timedelta(seconds=self.deps.settings.job_lease_seconds)
        query = select(Job.id).where(or_(Job.status == "queued", (Job.status == "running") & (Job.locked_at < stale)), Job.run_after <= now)
        if self.kinds is not None:
            query = query.where(Job.kind.in_(sorted(self.kinds)))
        candidates = session.scalars(query.order_by(Job.created_at).limit(5)).all()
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
        counts = {"turns": 0, "values": 0, "actions": 0, "facts": 0, "evalTranscripts": 0, "idempotencyKeys": 0}
        for tenant in tenants:
            with self.db.tenant(tenant) as session:
                done = sessions.purge(session, tenant, retention=timedelta(hours=self.deps.settings.session_retention_hours))
                done["facts"] = facts.purge(session, tenant)  # long-term memory past its TTL (ADR-0041)
                done["evalTranscripts"] = transcripts.purge(session, tenant)  # kept evaluation answers past their date (ADR-0050)
                done["idempotencyKeys"] = idempotency.purge(session, tenant)  # stored responses past 24 h (ADR-0059)
            counts = {k: counts[k] + done[k] for k in counts}
        with self.db.worker() as s:  # studio sign-in sessions that ended a day ago (ADR-0054); no tenant, like users
            counts["browserSessions"] = browser_login.purge(s)
            counts["appKeyUsage"] = app_keys.purge_usage(s)  # rate counters past the window (ADR-0057)
        if any(counts.values()):
            log.info("session retention purge deleted %s", counts)
        return counts

    async def loop(self) -> None:
        poll = self.deps.settings.worker_poll_seconds
        next_purge = 0.0
        while not self._stop.is_set():
            now = asyncio.get_running_loop().time()
            if self.purge and now >= next_purge:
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


class WorkerPool:
    """The loops of every lane in one process."""

    def __init__(self, db: Database, deps: RuntimeDeps, registry: Registry, lanes: list[Lane]) -> None:
        self.workers = [
            Worker(db, deps, registry, lane.kinds, purge=(i == 0 and j == 0))
            for i, lane in enumerate(lanes)
            for j in range(lane.concurrency)
        ]
        self._tasks: list[asyncio.Task[None]] = []

    def start(self) -> None:
        for i, w in enumerate(self.workers):
            name = "+".join(sorted(w.kinds or ())) or "all"
            self._tasks.append(asyncio.create_task(w.loop(), name=f"iakare-worker-{name}-{i}"))

    async def stop(self) -> None:
        for w in self.workers:
            w.stop()
        await asyncio.gather(*self._tasks, return_exceptions=True)
