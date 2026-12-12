"""Worker lanes (ADR-0042): each loop claims only its lane's job kinds, so an evaluation queued behind a bulk upload
runs without waiting for it; the lane spec is checked at startup; a separate process may serve a subset."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from iakare_api.config import Settings
from iakare_api.db import Database
from iakare_api.models import Job, utcnow
from iakare_api.runtime import worker as worker_mod
from iakare_api.runtime.worker import Lane, Worker, WorkerPool, parse_lanes
from iakare_api.worker import lanes_for


def test_lane_specs_are_checked():
    assert parse_lanes("ingest,reindex:2;eval:1") == [Lane(frozenset({"ingest", "reindex"}), 2), Lane(frozenset({"eval"}), 1)]
    for bad in (
        "ingest:2",
        "ingest,reindex:2;eval:1;eval:1",
        "ingest,reindex,eval,bogus:1",
        "ingest,reindex:0;eval",
        "ingest,reindex:17;eval",
    ):
        with pytest.raises(ValueError):
            parse_lanes(bad)
    assert lanes_for("ingest,reindex:4") == [Lane(frozenset({"ingest", "reindex"}), 4)]
    assert lanes_for("eval:2") == [Lane(frozenset({"eval"}), 2)]
    with pytest.raises(ValueError):
        lanes_for("bogus:1")


def test_an_evaluation_is_not_queued_behind_a_bulk_ingestion(db_url, monkeypatch):
    from iakare_api.main import create_app

    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    db: Database = app.state.db
    done: list[str] = []

    async def slow(session, deps, registry, payload):  # TEST-ONLY handlers
        await asyncio.sleep(0.05)
        done.append(payload["n"])

    async def fast(session, deps, registry, payload):
        done.append(payload["n"])

    monkeypatch.setitem(worker_mod.HANDLERS, "ingest", slow)
    monkeypatch.setitem(worker_mod.HANDLERS, "eval", fast)
    old = utcnow() - timedelta(minutes=5)
    with db.tenant("local") as s:
        for i in range(20):
            s.add(Job(tenant_id="local", kind="ingest", payload={"n": f"doc-{i}"}, idempotency_key=f"t-{i}", created_at=old, run_after=old))
        s.add(Job(tenant_id="local", kind="eval", payload={"n": "eval"}, idempotency_key="t-eval", created_at=utcnow(), run_after=old))
        s.commit()

    async def go() -> None:
        pool = WorkerPool(db, app.state.runtime, app.state.registry, parse_lanes("ingest,reindex:2;eval:1"))
        pool.start()
        for _ in range(200):
            await asyncio.sleep(0.02)
            if "eval" in done:
                break
        await pool.stop()

    asyncio.run(go())
    assert "eval" in done and done.index("eval") < 5, done  # a single FIFO loop would run it 21st
    assert len(set(done)) == len(done)  # no job ran twice across the loops
    with db.tenant("local") as s:
        assert {j.status for j in s.scalars(select(Job).where(Job.kind == "eval"))} == {"succeeded"}

    single = Worker(db, app.state.runtime, app.state.registry, frozenset({"eval"}))
    assert asyncio.run(single.run_once()) is False  # the eval lane never picks up the queued ingestion jobs
    app.state.db.engine.dispose()
