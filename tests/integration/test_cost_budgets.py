"""Monthly cost budgets per tenant, project and design (ADR-0045): nesting, spend, blocking, alerts, forecast and
what drives the spend. Runs with a cost are written directly, as the runtime would record them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from iakare_api.models import CostBudget, Run
from iakare_api.runtime import budgets
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE, rt  # noqa: F401 - the fixture
from tests.runtime.fakes import stack_document

PRICED = "gemini-3.5-flash-lite"  # in the dated price table (ADR-0022)


def _design(client: TestClient, name: str, project_id: str | None = None, model: str = PRICED) -> tuple[str, str]:
    if project_id is None:
        project_id = client.post("/api/v1/projects", json={"name": f"p-{name}"}).json()["id"]
    doc = stack_document()
    for node in doc["nodes"]:
        if node["componentRef"].startswith("model."):
            node["config"]["modelId"] = model
    r = client.post("/api/v1/stacks", json={"projectId": project_id, "name": name, "document": doc})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "v1"}).status_code in (200, 201)
    return project_id, sid


def _spend(client: TestClient, sid: str, usd: float, source: str = "request", at: datetime | None = None, n: int = 1) -> None:
    with client.app.state.db.tenant("local") as s:  # type: ignore[attr-defined]
        for _ in range(n):
            s.add(
                Run(
                    tenant_id="local",
                    stack_id=sid,
                    revision=1,
                    principal="alice",
                    status="succeeded",
                    model=PRICED,
                    latency_ms=10.0,
                    input_tokens=9000,
                    output_tokens=100,
                    spans=[],
                    source=source,
                    cost_usd=usd,
                    created_at=at or datetime.now(UTC),
                )
            )
        s.commit()


def _put(client: TestClient, **body: Any) -> Any:
    return client.put("/api/v1/budgets", json=body)


def _ask(client: TestClient, sid: str) -> Any:
    return client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "How long do refunds take?"})


def test_budgets_nest_inside_their_parents(rt):  # noqa: F811
    client, *_ = rt
    pid, sid = _design(client, "nest")
    assert _put(client, scope="tenant", scopeId="local", monthlyUsd=10).status_code == 201
    over = _put(client, scope="project", scopeId=pid, monthlyUsd=20)
    assert over.status_code == 409 and over.json()["title"] == "Budget above its parent"
    assert _put(client, scope="project", scopeId=pid, monthlyUsd=5).status_code == 201
    assert _put(client, scope="stack", scopeId=sid, monthlyUsd=6).status_code == 409  # above its project
    assert _put(client, scope="stack", scopeId=sid, monthlyUsd=2).status_code == 201
    lower = _put(client, scope="tenant", scopeId="local", monthlyUsd=1)
    assert lower.status_code == 409 and lower.json()["title"] == "Budget below a budget inside it"
    again = _put(client, scope="stack", scopeId=sid, monthlyUsd=3, onReach="alert")
    assert again.status_code == 200 and again.json()["onReach"] == "alert"
    assert _put(client, scope="stack", scopeId="no-such-stack", monthlyUsd=1).status_code == 404
    assert _put(client, scope="tenant", scopeId="local", monthlyUsd=10, timezone="Mars/Olympus").status_code == 422
    assert {b["scope"] for b in client.get("/api/v1/budgets").json()} == {"tenant", "project", "stack"}


def test_a_spent_blocking_budget_refuses_runs_and_raises_alerts(rt):  # noqa: F811
    client, provider, *_ = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    pid, sid = _design(client, "block")
    _, other = _design(client, "other", project_id=pid)
    assert _put(client, scope="project", scopeId=pid, monthlyUsd=2.0, thresholds=[0.5, 1.0]).status_code == 201
    _spend(client, sid, 1.2)
    status = client.get("/api/v1/budgets", params={"scope": "project"}).json()[0]
    assert status["spentUsd"] == 1.2 and status["usedFraction"] == 0.6 and not status["reached"]
    assert [a["threshold"] for a in status["alerts"] if a["kind"] == "threshold"] == [0.5]  # a forecast may join it
    assert _ask(client, sid).status_code == 200  # under the limit

    _spend(client, other, 0.9)  # another design of the same project: the project's budget counts both
    refused = _ask(client, sid)
    assert refused.status_code == 429 and refused.json()["detail"].startswith("monthly_cost_budget: the project budget")
    calls = len(provider.requests)
    assert _ask(client, other).status_code == 429 and len(provider.requests) == calls  # nothing was called
    alerts = client.get("/api/v1/budgets", params={"scope": "project"}).json()[0]["alerts"]
    assert [a["threshold"] for a in alerts if a["kind"] == "threshold"] == [0.5, 1.0]  # each once

    # Alert only: runs go on, the alert stays recorded.
    assert _put(client, scope="project", scopeId=pid, monthlyUsd=2.0, onReach="alert").status_code == 200
    assert _ask(client, sid).status_code == 200


def test_an_unpriced_model_under_a_blocking_budget_fails_closed(rt):  # noqa: F811
    client, *_ = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    _, sid = _design(client, "unpriced", model="fake-chat")
    assert _ask(client, sid).status_code == 200  # no budget: nothing to check
    assert _put(client, scope="stack", scopeId=sid, monthlyUsd=5).status_code == 201
    r = _ask(client, sid)
    assert r.status_code == 422 and r.json()["detail"].startswith("budget_unverifiable")
    assert _put(client, scope="stack", scopeId=sid, monthlyUsd=5, onReach="alert").status_code == 200
    assert _ask(client, sid).status_code == 200  # an alert-only budget never blocks


def test_forecast_and_period_in_the_budget_time_zone(rt):  # noqa: F811
    client, *_ = rt
    _, sid = _design(client, "forecast")
    assert _put(client, scope="stack", scopeId=sid, monthlyUsd=10, timezone="America/Sao_Paulo").status_code == 201
    now = datetime(2026, 12, 11, 3, 0, tzinfo=UTC)  # 11 Dec, 00:00 in São Paulo: 10 of 31 days gone
    _spend(client, sid, 4.0, at=datetime(2026, 12, 5, 12, 0, tzinfo=UTC))
    _spend(client, sid, 9.0, at=datetime(2026, 12, 1, 2, 0, tzinfo=UTC))  # 30 Nov in São Paulo: last month
    with client.app.state.db.tenant("local") as s:  # type: ignore[attr-defined]
        budget = s.scalar(select(CostBudget).where(CostBudget.scope_id == sid))
        assert budget is not None
        st = budgets.status_of(s, budget, now)
        assert st.period.label == "2026-12" and st.spent_usd == 4.0
        assert st.projected_usd is not None and round(st.projected_usd, 2) == round(4.0 / (10 / 31), 2)  # 12.40
        assert st.exhausts_on() == "2026-12-26"  # 10 USD at 4 USD per 10 days: day 25 ends on the 25th
        assert [(a.kind, a.threshold) for a in budgets.record_alerts(s, st)] == [("forecast", 1.0)]
        assert budgets.record_alerts(s, st) == []  # once per month
        early = budgets.status_of(s, budget, datetime(2026, 12, 2, 12, 0, tzinfo=UTC))
        assert early.projected_usd is None  # too early in the month to project
        s.rollback()


def test_drivers_show_where_the_spend_goes_and_why(rt):  # noqa: F811
    client, *_ = rt
    pid, sid = _design(client, "drivers")
    _, small = _design(client, "small", project_id=pid)
    _spend(client, sid, 0.5, n=4)
    _spend(client, sid, 1.0, source="eval", n=3)
    _spend(client, small, 0.1)
    budget = _put(client, scope="project", scopeId=pid, monthlyUsd=100).json()
    d = client.get(f"/api/v1/budgets/{budget['id']}/drivers").json()
    assert d["totalUsd"] == 5.1
    assert [(r["name"], r["usd"]) for r in d["byDesign"]] == [("drivers", 5.0), ("small", 0.1)]
    assert {r["source"]: r["runs"] for r in d["bySource"]} == {"request": 5, "eval": 3}
    rules = {o["rule"] for o in d["opportunities"]}
    # Eval is 3 of 5.1 USD; one design is 98% of the spend; 9,000 input tokens per run against 100 out.
    assert {"evaluation_share", "concentration", "large_context"} <= rules
    for o in d["opportunities"]:
        assert set(o) == {"rule", "severity", "subject", "evidence", "suggestion"}
    assert client.delete(f"/api/v1/budgets/{budget['id']}").status_code == 204
    assert client.get(f"/api/v1/budgets/{budget['id']}/drivers").status_code == 404


def test_period_boundaries() -> None:
    p = budgets.Period.of("UTC", datetime(2026, 2, 14, 12, 0, tzinfo=UTC))
    assert p.label == "2026-02" and p.end - p.start == timedelta(days=28) and round(p.elapsed, 3) == round(13.5 / 28, 3)
    sp = budgets.Period.of("America/Sao_Paulo", datetime(2027, 1, 1, 1, 0, tzinfo=UTC))  # still 31 Dec there
    assert sp.label == "2026-12"


def test_the_budgets_of_one_design(rt):  # noqa: F811
    """The studio panel: the design's own, its project's and its tenant's budget, set or not, with who may edit."""
    client, *_ = rt
    pid, sid = _design(client, "panel")
    assert _put(client, scope="project", scopeId=pid, monthlyUsd=3).status_code == 201
    scopes = client.get(f"/api/v1/budgets/for-design/{sid}").json()["scopes"]
    assert [(s["scope"], s["scopeId"], s["budget"] is not None, s["canEdit"]) for s in scopes] == [
        ("stack", sid, False, True),
        ("project", pid, True, True),
        ("tenant", "local", False, True),
    ]
    assert scopes[0]["name"] == "panel" and scopes[1]["budget"]["monthlyUsd"] == 3
    assert client.get("/api/v1/budgets/for-design/no-such-stack").status_code == 404
