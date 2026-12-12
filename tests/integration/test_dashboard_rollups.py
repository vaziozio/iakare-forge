"""Runs view pre-aggregation (ADR-0042): closed UTC days come from `run_rollups`, computed once from the runs; open days
are read run by run; both give the same figures; latency percentiles are within the histogram's 2%."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.models import EvalScore, Run, RunRollup, Stack
from iakare_api.runtime import dashboard
from tests.integration.loopback import LOOPBACK
from tests.runtime.fakes import runnable_stack

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)


@pytest.fixture
def seeded(db_url):
    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    client = TestClient(app, client=LOOPBACK)
    project = client.post("/api/v1/projects", json={"name": "rollups"}).json()
    doc = runnable_stack("chat").model_dump(mode="json", exclude_none=True)
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "rollups", "document": doc}).json()["id"]
    rng = random.Random(7)
    latencies: list[float] = []
    with app.state.db.tenant("local") as s:
        for i in range(400):  # TEST-ONLY rows over 10 days, two versions, some failures, unpriced and judged runs
            created = NOW - timedelta(hours=rng.uniform(0, 240))
            ok = rng.random() > 0.1
            latency = rng.uniform(300, 4000)
            run = Run(
                tenant_id="local",
                stack_id=sid,
                revision=1 + (i % 2),
                principal="p",
                status="succeeded" if ok else "failed",
                error_code=None if ok else "timeout",
                model="m-a" if i % 2 else "m-b",
                latency_ms=latency,
                input_tokens=100,
                output_tokens=10,
                spans=[],
                source="request",
                cost_usd=None if i % 50 == 0 else 0.001,
                cost_note="no price" if i % 50 == 0 else "2026-12-08",
                created_at=created,
            )
            s.add(run)
            s.flush()
            if ok:
                latencies.append(latency)
            if i % 4 == 0:
                s.add(
                    EvalScore(
                        tenant_id="local",
                        stack_id=sid,
                        project_id=project["id"],
                        revision=run.revision,
                        run_id=run.id,
                        source="online",
                        metric="faithfulness",
                        metric_version="v1",
                        prompt_version="test",
                        status="evaluated",
                        score=0.5 + (i % 3) / 4,
                        created_at=created,
                    )
                )
        s.commit()
    yield app, sid, latencies
    app.state.db.engine.dispose()


def _build(app, sid, days=14):
    with app.state.db.tenant("local") as s:
        stack = s.get(Stack, sid)
        assert stack is not None
        return dashboard.build(s, stack, days, "request", now=NOW)


def _rollups(app) -> int:
    with app.state.db.tenant("local") as s:
        return int(s.scalar(select(func.count()).select_from(RunRollup)) or 0)


def test_closed_days_are_materialized_once_and_give_the_same_figures(seeded):
    app, sid, latencies = seeded
    first = _build(app, sid)
    assert first["preaggregated"] == {"closedDays": 13, "openDays": 1, "grace": "PT1H"}
    stored = _rollups(app)
    assert stored >= 13  # a marker per closed day plus one row per day, version and model with runs
    second = _build(app, sid)
    assert _rollups(app) == stored  # read, not recomputed
    assert second == first
    totals = first["totals"]
    assert totals["runs"] == 400 and sum(d["runs"] for d in first["daily"]) == 400
    assert totals["cost"]["usd"] is None and totals["cost"]["withoutEstimate"] == 8  # one unpriced run hides the total
    assert totals["judged"]["faithfulness"]["scored"] == 100
    exact = sorted(latencies)
    for q in (50, 95):
        true = exact[max(1, math.ceil(q / 100 * len(exact))) - 1]
        assert true <= totals["latencyMs"][f"p{q}"] <= true * 1.02 + 0.1


def test_the_window_matches_a_cold_computation_from_runs(seeded):
    app, sid, _ = seeded
    warm_source = _build(app, sid)  # materializes
    with app.state.db.tenant("local") as s:
        stack = s.get(Stack, sid)
        assert stack is not None
        groups = dashboard._from_runs(s, stack, "request", NOW - timedelta(days=13, hours=15), NOW + timedelta(days=1))
    cold = dashboard.Agg()
    for agg in groups.values():
        cold.merge(agg)
    assert cold.figures() == {k: v for k, v in warm_source["totals"].items() if k != "errorsByCode"}


def test_stale_rollup_versions_are_recomputed(seeded, monkeypatch):
    app, sid, _ = seeded
    before = _build(app, sid)
    monkeypatch.setattr(dashboard, "ROLLUP_VERSION", dashboard.ROLLUP_VERSION + 1)
    assert _build(app, sid) == before
    with app.state.db.tenant("local") as s:
        versions = {r.data["v"] for r in s.scalars(select(RunRollup))}
    assert versions == {dashboard.ROLLUP_VERSION}
