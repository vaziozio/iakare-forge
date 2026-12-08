"""Judged and online evaluation through the API (ADR-0021): a design's evaluator samples real runs, a TEST-ONLY judge
scores them in the background, the scores reach the run, the summary and the trace, and no content is stored.
Offline: a rubric and judged metrics in an evaluation run, gated."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from qdrant_client import AsyncQdrantClient
from sqlalchemy import select

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.models import EvalScore
from iakare_api.runtime.telemetry import RunTraces, root_span_id
from iakare_api.runtime.worker import Worker
from iakare_booking_demo.server import build_server
from iakare_core.planner.wizard import WizardInput, build_stack
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.providers.base import ChatRequest, Completion
from iakare_runtime.tools.mcp_toolkit import McpToolkit
from iakare_runtime.vector import QdrantIndex
from tests.integration.test_actions_api import PROPOSE
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_agent_actions import NOW, VALUES, booking_stack

QUESTION = "amanhã 10h com a Ana"
CONTENT_WORDS = (QUESTION, "Confirma?", VALUES["customer_phone"], VALUES["customer_name"], "2026-12-09T10:00")


class FakeJudge:
    """TEST-ONLY judge: a fixed reply per metric, recognised by its system prompt. It decides nothing about the run."""

    def __init__(self, fail: RuntimeFailure | None = None) -> None:
        self.requests: list[ChatRequest] = []
        self.fail = fail

    async def generate(self, request: ChatRequest) -> Completion:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        if "factual claims" in request.system:
            reply: dict[str, Any] = {"claims": [{"claim": "x", "supported": True}] * 2 + [{"claim": "y", "supported": False}]}
        elif "RUBRIC" in request.system:
            reply = {"label": "pass" if "confirm" in request.messages[0].content else "fail"}
        else:
            reply = {"label": "relevant"}
        return Completion(json.dumps(reply), request.model, 120, 9, "judge-req")


def evaluated_design(sample_rate: float = 1.0, metrics: list[str] | None = None) -> dict[str, Any]:
    """The booking design plus the wizard's quality loop (telemetry → evaluator, judge model on its judge port)."""
    spec = booking_stack()
    loop, _, _ = build_stack(WizardInput(useCase="docs_qa", modelProvider="gemini", priority="balanced"), "balanced")  # type: ignore[arg-type]
    for node in loop.nodes:
        if node.id in ("otel", "eval", "judge"):
            if node.id == "eval":
                node.config.update(
                    sampleRate=sample_rate, metrics=metrics or ["latency", "faithfulness", "answer_relevance", "cost", "recall_at_k"]
                )
            if node.id == "judge":
                node.config["modelId"] = "fake-judge"
            spec.nodes.append(node)
    ids = {n.id for n in spec.nodes}
    spec.edges += [e for e in loop.edges if e.target.node in ("otel", "eval") and e.source.node in ids]
    return spec.model_dump(mode="json", exclude_none=True)


@pytest.fixture
def online(db_url):
    def make(**settings: Any) -> Any:
        app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False, **settings))
        server = build_server(clock=lambda: NOW)
        state: dict[str, Any] = {"provider": ScriptedProvider(PROPOSE), "judge": FakeJudge()}
        app.state.runtime.provider_factory = lambda kind, config, refs, secrets: (
            state["judge"] if config.get("modelId") == "fake-judge" else state["provider"]
        )
        app.state.runtime.index_factory = lambda: QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
        app.state.runtime.toolkit_factory = lambda qid, config, refs, secrets: McpToolkit(qid, server, config)
        exporter = InMemorySpanExporter()
        app.state.runtime.traces = RunTraces(SimpleSpanProcessor(exporter))
        return app, state, exporter

    apps: list[Any] = []

    def start(design: dict[str, Any] | None = None, **settings: Any) -> tuple[TestClient, dict[str, Any], str, Any, Any]:
        app, state, exporter = make(**settings)
        client = TestClient(app)
        client.__enter__()  # runs the lifespan: the online scorer starts
        apps.append(client)
        project = client.post("/api/v1/projects", json={"name": f"online-{len(apps)}"}).json()
        doc = design or evaluated_design()
        sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "booking", "document": doc}).json()["id"]
        assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "with evaluator"}).status_code in (200, 201)
        client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
        return client, state, sid, exporter, app

    yield start
    for client in apps:
        client.__exit__(None, None, None)
        client.app.state.db.engine.dispose()  # type: ignore[attr-defined]


def wait_scores(client: TestClient, sid: str, run_id: str, timeout_s: float = 10.0) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout_s
    while True:
        scores = client.get(f"/api/v1/stacks/{sid}/runs/{run_id}").json()["scores"]
        if scores and all(s["status"] != "queued" for s in scores):
            return scores
        assert time.monotonic() < deadline, scores
        time.sleep(0.05)


def ask(client: TestClient, sid: str) -> dict[str, Any]:
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": QUESTION, "sessionValues": VALUES})
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_a_sampled_run_is_scored_after_the_response_with_no_content_stored(online):
    client, state, sid, exporter, app = online()
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["online"] is True and status["judged"] == ["faithfulness", "answer_relevance"]
    assert set(status["notMeasured"]) == {"cost", "recall_at_k"} and status["everyRun"] == ["latency"]

    body = ask(client, sid)
    assert body["answer"].endswith("Confirma?")  # the run itself is untouched
    scores = {s["metric"]: s for s in wait_scores(client, sid, body["runId"])}
    f, r = scores["faithfulness"], scores["answer_relevance"]
    assert (f["status"], f["score"], f["label"]) == ("evaluated", 0.6667, "2/3 supported")
    assert (r["status"], r["score"], r["label"]) == ("evaluated", 1.0, "relevant")
    assert f["judgeModel"] == "fake-judge" and f["judgeComponent"] == "model.gemini" and f["promptVersion"] == "judge-v1"
    assert f["inclusionProbability"] == 1.0 and f["metricVersion"] == "faithfulness@1" and f["source"] == "online"

    # The judge saw what the model received: the question and the tool step, inside delimiters.
    faith = next(q for q in state["judge"].requests if "factual claims" in q.system)
    assert QUESTION in faith.messages[0].content and "tool book (pending)" in faith.messages[0].content

    # Nothing of the content is stored or exported.
    with app.state.db.session_factory() as s:
        rows = s.scalars(select(EvalScore)).all()
        stored = json.dumps([{c.name: getattr(r, c.name) for c in EvalScore.__table__.columns} for r in rows], default=str)
    exported = json.dumps(
        [[dict(e.attributes or {}) for e in sp.events] + [dict(sp.attributes or {})] for sp in exporter.get_finished_spans()]
    )
    for word in CONTENT_WORDS:
        assert word not in stored and word not in exported, word

    # Scores are children of the run's root span, with the GenAI evaluation event.
    spans = exporter.get_finished_spans()
    root = next(sp for sp in spans if sp.name.startswith("invoke_agent"))
    assert root.context.span_id == root_span_id(body["runId"])
    ev = next(sp for sp in spans if sp.name == "evaluation faithfulness")
    assert ev.parent is not None and ev.parent.span_id == root.context.span_id and ev.context.trace_id == root.context.trace_id
    event = ev.events[0]
    assert event.name == "gen_ai.evaluation.result" and event.attributes["gen_ai.evaluation.score.value"] == 0.6667  # type: ignore[index]

    summary = client.get(f"/api/v1/stacks/{sid}/eval/online").json()
    assert summary["runs"]["total"] == 1 and summary["runs"]["errorRate"]["value"] == 0.0
    assert summary["judged"]["faithfulness"]["evaluated"] == 1 and summary["judged"]["faithfulness"]["mean"] == 0.6667
    assert summary["judged"]["answer_relevance"]["judges"] == ["model.gemini fake-judge"]


def test_a_judge_failure_is_recorded_and_never_changes_the_run(online):
    client, state, sid, _, _ = online()
    state["judge"] = FakeJudge(fail=RuntimeFailure(ErrorCode.unauthenticated, "bad key"))
    body = ask(client, sid)
    scores = wait_scores(client, sid, body["runId"])
    assert {(s["status"], s["reason"]) for s in scores} == {("failed", "unauthenticated")}
    assert client.get(f"/api/v1/stacks/{sid}/runs/{body['runId']}").json()["status"] == "succeeded"


def test_not_sampled_budget_and_fixed_answers_are_told_apart(online):
    client, _, sid, _, _ = online(evaluated_design(sample_rate=0))
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["online"] is False and status["offReason"] == "sampleRate is 0"
    body = ask(client, sid)
    assert client.get(f"/api/v1/stacks/{sid}/runs/{body['runId']}").json()["scores"] == []

    client, state, sid, _, _ = online(eval_daily_judge_calls=1)  # two metrics need two calls
    body = ask(client, sid)
    scores = client.get(f"/api/v1/stacks/{sid}/runs/{body['runId']}").json()["scores"]
    assert {(s["status"], s["reason"]) for s in scores} == {("skipped", "budget")} and not state["judge"].requests


def test_scores_queued_when_the_process_stopped_are_marked_interrupted(online):
    client, _, sid, _, app = online()
    body = ask(client, sid)
    wait_scores(client, sid, body["runId"])
    with app.state.db.session_factory() as s:
        for row in s.scalars(select(EvalScore)):
            row.status, row.score = "queued", None
        s.commit()
    assert app.state.runtime.online.recover() == 2  # what a new process does at startup
    scores = client.get(f"/api/v1/stacks/{sid}/runs/{body['runId']}").json()["scores"]
    assert {(s["status"], s["reason"]) for s in scores} == {("failed", "interrupted")}


def _dataset(rubric: bool = True) -> str:
    expect: dict[str, Any] = {"proposed": {"tool": "book"}}
    if rubric:
        expect["rubric"] = "The agent asks the user to confirm before booking."
    case = {"id": "book", "now": "2026-12-08T09:00:00-03:00", "sessionValues": VALUES, "turns": [{"user": QUESTION, "expect": expect}]}
    return json.dumps(case) + "\n"


def test_offline_rubric_and_judged_metrics_are_gated(online):
    client, _, sid, _, app = online()
    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets",
        params={"name": "judged"},
        content=_dataset(),
        headers={"Content-Type": "application/x-ndjson"},
    ).json()
    assert ds["rubrics"] == 1
    policies = [{"metric": "faithfulness", "op": ">=", "value": 0.9, "minCases": 1}, {"metric": "taskSuccess", "op": "==", "value": 1}]
    run = client.post(
        f"/api/v1/stacks/{sid}/eval/runs",
        json={"datasetId": ds["id"], "targets": [{}], "judgedMetrics": ["faithfulness"], "policies": policies},
    )
    assert run.status_code == 202, run.text
    assert run.json()["judge"]["model"] == "fake-judge" and run.json()["judge"]["promptVersion"] == "judge-v1"
    asyncio.run(Worker(app.state.db, app.state.runtime, app.state.registry).run_until_idle())
    report = client.get(f"/api/v1/stacks/{sid}/eval/runs/{run.json()['id']}").json()["report"]
    turn = report["results"][0]["turns"][0]
    assert any(a["name"] == "rubric" and a["passed"] for a in turn["assertions"])
    assert {j["metric"]: j["score"] for j in turn["judged"]} == {"faithfulness": 0.6667, "task_success": 1.0}
    target = report["targets"]["r1"]
    assert target["faithfulness"]["scored"] == 1 and target["taskSuccess"]["value"] == 1.0
    gate = client.get(f"/api/v1/stacks/{sid}/eval/runs/{run.json()['id']}/gate").json()
    assert gate["status"] == "fail" and [c["status"] for c in gate["checks"]] == ["fail", "pass"]  # 0.6667 < 0.9
    # Evaluation turns are offline: the online figures count real requests only.
    assert client.get(f"/api/v1/stacks/{sid}/eval/online").json()["runs"]["total"] == 0
    scores = client.get(f"/api/v1/stacks/{sid}/runs/{turn['runId']}").json()["scores"]
    assert {s["source"] for s in scores} == {"offline"}


def test_a_run_that_needs_a_judge_without_one_is_refused(online):
    client, _, sid, _, _ = online(booking_stack().model_dump(mode="json", exclude_none=True))
    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets",
        params={"name": "judged"},
        content=_dataset(),
        headers={"Content-Type": "application/x-ndjson"},
    ).json()
    r = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": ds["id"], "targets": [{}]})
    assert r.status_code == 422 and "judge" in r.json()["detail"]
    assert client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"] is None
