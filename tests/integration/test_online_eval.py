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
from tests.integration.loopback import LOOPBACK
from tests.integration.test_actions_api import PROPOSE
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_agent_actions import LIST, NOW, VALUES, booking_stack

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
        client = TestClient(app, client=LOOPBACK)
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
    assert f["judgeModel"] == "fake-judge" and f["judgeComponent"] == "model.gemini" and f["promptVersion"] == "judge-v3"
    assert f["inclusionProbability"] == 1.0 and f["metricVersion"] == "faithfulness@1" and f["source"] == "online"

    # The judge saw what the model received: the question and the tool step, inside delimiters.
    faith = next(q for q in state["judge"].requests if "factual claims" in q.system)
    assert QUESTION in faith.messages[0].content and "tool book (pending)" in faith.messages[0].content

    # Nothing of the content is stored or exported.
    with app.state.db.tenant("local") as s:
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
    with app.state.db.tenant("local") as s:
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
    assert run.json()["judge"]["model"] == "fake-judge" and run.json()["judge"]["promptVersion"] == "judge-v3"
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


def test_offline_faithfulness_is_not_judged_on_a_platform_text(online):
    """The step-limit reply is the platform's text, not the model's: faithfulness is skipped as online, and the rubric,
    which may ask for that outcome, is still judged (ADR-0037)."""
    client, state, sid, _, app = online()
    state["provider"] = ScriptedProvider([Completion("", "fake-chat", 9, 3, tool_calls=(LIST,))])  # never stops calling
    case = {"id": "free", "sessionValues": VALUES, "turns": [{"user": QUESTION, "expect": {"rubric": "The agent confirms first."}}]}
    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets",
        params={"name": "step-limit"},
        content=json.dumps(case) + "\n",
        headers={"Content-Type": "application/x-ndjson"},
    ).json()
    run = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": ds["id"], "targets": [{}], "judgedMetrics": ["faithfulness"]})
    assert run.status_code == 202, run.text
    asyncio.run(Worker(app.state.db, app.state.runtime, app.state.registry).run_until_idle())
    report = client.get(f"/api/v1/stacks/{sid}/eval/runs/{run.json()['id']}").json()["report"]
    turn = report["results"][0]["turns"][0]
    assert turn["stopReason"] == "max_steps"
    judged = {j["metric"]: (j["status"], j["reason"]) for j in turn["judged"]}
    assert judged == {"faithfulness": ("skipped", "answer_max_steps"), "task_success": ("evaluated", None)}
    assert len(state["judge"].requests) == 1 and "RUBRIC" in state["judge"].requests[0].system
    assert report["targets"]["r1"]["faithfulness"]["scored"] == 0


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


def priced_design() -> dict[str, Any]:
    """The evaluated design with its answering model set to a model in the price table (ADR-0022)."""
    doc = evaluated_design()
    for node in doc["nodes"]:
        if node["componentRef"].startswith("model.") and node["id"] != "judge":
            node["config"]["modelId"] = "gemini-3.5-flash-lite"
    return doc


def test_run_cost_is_estimated_from_the_dated_price_table(online):
    client, _, sid, _, _ = online(priced_design())
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert "cost" in status["everyRun"] and "cost" not in status["notMeasured"]

    body = ask(client, sid)
    expected = (2 * 9 * 0.30 + 2 * 3 * 2.50) / 1_000_000  # two model calls, 9 in / 3 out tokens each
    assert body["cost"]["usd"] == pytest.approx(expected) and body["cost"]["prices"] == "2026-12-08"
    assert body["cost"]["estimated"] is True and "embeddings" in body["cost"]["notIncluded"]
    assert client.get(f"/api/v1/stacks/{sid}/runs/{body['runId']}").json()["cost"]["usd"] == pytest.approx(expected)
    listed = client.get(f"/api/v1/stacks/{sid}/runs").json()["items"][0]
    assert listed["costUsd"] == pytest.approx(expected) and listed["costNote"] == "2026-12-08"

    scores = wait_scores(client, sid, body["runId"])
    assert {s["costUsd"] for s in scores} == {None}  # the TEST-ONLY judge model has no price
    summary = client.get(f"/api/v1/stacks/{sid}/eval/online").json()
    assert summary["runs"]["cost"]["usd"] == pytest.approx(expected) and summary["runs"]["cost"]["withoutEstimate"] == 0
    assert summary["judgeCost"]["usd"] is None and summary["judgeCost"]["withoutEstimate"] == 2
    assert summary["judgeCost"]["partialUsd"] == 0.0 and summary["judgeCost"]["reason"]


def test_a_model_outside_the_price_table_has_no_cost_and_says_why(online):
    client, _, sid, _, _ = online()
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["notMeasured"]["cost"].startswith("no price for gemini/")
    body = ask(client, sid)
    assert body["cost"]["usd"] is None and body["cost"]["reason"].startswith("no price for gemini/")


def _sqlite_path(app: Any) -> str:
    url = app.state.db.engine.url
    if url.get_backend_name() != "sqlite":
        pytest.skip("SQLite locking only")
    return str(url.database)


def test_scores_are_stored_once_a_busy_database_frees(online, caplog):
    """A request holds SQLite's write lock while the model answers; the scorer waits and retries, it never gives up
    on the first 'database is locked' (seen live on 2026-12-08: scores stuck as queued)."""
    import sqlite3
    import threading

    client, state, sid, _, app = online(sqlite_busy_timeout_s=0.05)
    path = _sqlite_path(app)
    app.state.runtime.online.retry_delays_s = (0.2, 0.4, 0.8, 1.6)
    holder = sqlite3.connect(path, timeout=5, check_same_thread=False)
    judge = state["judge"]
    original = judge.generate

    async def locking_generate(request: ChatRequest) -> Completion:
        if not judge.requests:  # first judge call: another writer takes the database for a while
            holder.execute("BEGIN IMMEDIATE")
            threading.Timer(0.5, holder.commit).start()
        return await original(request)

    judge.generate = locking_generate
    body = ask(client, sid)
    scores = wait_scores(client, sid, body["runId"], timeout_s=15)
    holder.close()
    assert {s["status"] for s in scores} == {"evaluated"}
    assert any("database busy" in r.getMessage() for r in caplog.records)  # the first write really hit the lock


def test_an_unexpected_error_fails_the_scores_instead_of_leaving_them_queued(online, monkeypatch):
    from iakare_api.runtime import scoring

    async def broken(*_: Any, **__: Any) -> Any:
        raise ValueError("boom")

    client, _, sid, _, _ = online()
    monkeypatch.setattr(scoring, "judge_all", broken)
    body = ask(client, sid)
    scores = wait_scores(client, sid, body["runId"])
    assert {(s["status"], s["reason"]) for s in scores} == {("failed", "internal")}


class AnsweringAndJudging:
    """TEST-ONLY: one model that both answers (scripted) and judges (fixed replies), told apart by the judge's prompt."""

    def __init__(self, answers: Any, judge: FakeJudge) -> None:
        self.answers, self.judge = answers, judge

    async def generate(self, request: ChatRequest) -> Completion:
        if request.system.startswith("You are an evaluator."):
            return await self.judge.generate(request)
        return await self.answers.generate(request)  # type: ignore[no-any-return]


def _without_judge(doc: dict[str, Any]) -> dict[str, Any]:
    doc["nodes"] = [n for n in doc["nodes"] if n["id"] != "judge"]
    doc["edges"] = [e for e in doc["edges"] if "judge" not in (e["source"]["node"], e["target"]["node"])]
    return doc


def test_without_a_judge_the_answering_model_judges_and_is_labelled_self_judged(online):
    client, state, sid, _, app = online(_without_judge(evaluated_design()))
    state["provider"] = AnsweringAndJudging(state["provider"], state["judge"])
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["online"] is True and status["judgeProblem"] is None
    assert status["judge"] == {"node": "model", "component": "model.gemini", "model": "fake-chat", "selfJudged": True}

    body = ask(client, sid)
    scores = wait_scores(client, sid, body["runId"])
    assert {(s["status"], s["judgeModel"], s["selfJudged"]) for s in scores} == {("evaluated", "fake-chat", True)}
    assert state["judge"].requests  # the answering model was asked to judge
    summary = client.get(f"/api/v1/stacks/{sid}/eval/online").json()
    assert summary["judged"]["faithfulness"]["judges"] == ["model.gemini fake-chat (self-judged)"]

    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets",
        params={"name": "judged"},
        content=_dataset(),
        headers={"Content-Type": "application/x-ndjson"},
    ).json()
    run = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": ds["id"], "targets": [{}]})
    assert run.status_code == 202, run.text
    assert run.json()["judge"]["selfJudged"] is True and run.json()["judge"]["node"] == "model"
    asyncio.run(Worker(app.state.db, app.state.runtime, app.state.registry).run_until_idle())
    report = client.get(f"/api/v1/stacks/{sid}/eval/runs/{run.json()['id']}").json()
    assert report["status"] == "succeeded", report.get("error")
    turn = report["report"]["results"][0]["turns"][0]
    offline = client.get(f"/api/v1/stacks/{sid}/runs/{turn['runId']}").json()["scores"]
    assert {(s["source"], s["selfJudged"]) for s in offline} == {("offline", True)}


def test_an_explicit_judge_that_is_the_answering_model_is_refused(online):
    doc = evaluated_design()
    next(n for n in doc["nodes"] if n["id"] == "judge")["config"]["modelId"] = "fake-chat"  # same component and model
    client, state, sid, _, _ = online(doc)
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["online"] is False and status["judge"] is None
    assert "is the answering model" in status["offReason"] and status["judgeProblem"] == status["offReason"]

    body = ask(client, sid)  # the run itself is never blocked by its evaluator
    assert body["answer"] and client.get(f"/api/v1/stacks/{sid}/runs/{body['runId']}").json()["scores"] == []
    assert not state["judge"].requests
    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets",
        params={"name": "judged"},
        content=_dataset(),
        headers={"Content-Type": "application/x-ndjson"},
    ).json()
    r = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": ds["id"], "targets": [{}]})
    assert r.status_code == 422 and "is the answering model" in r.json()["detail"]


def test_the_answering_node_wired_to_the_judge_port_is_refused_too(online):
    doc = _without_judge(evaluated_design())
    doc["edges"].append(
        {
            "id": "e-model-judge",
            "kind": "dependency",
            "source": {"node": "model", "port": "inference"},
            "target": {"node": "eval", "port": "judge"},
        }
    )
    client, _, sid, _, _ = online(doc)
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["online"] is False and "'model' is the answering model" in status["offReason"]


def test_an_explicit_different_judge_is_not_self_judged(online):
    client, _, sid, _, _ = online()
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["judge"]["selfJudged"] is False and status["judge"]["model"] == "fake-judge"
    scores = wait_scores(client, sid, ask(client, sid)["runId"])
    assert {s["selfJudged"] for s in scores} == {False}


def test_a_judge_left_on_its_default_model_falls_back_to_self_judged(online):
    """What the wizard builds: a judge node of the answering provider with no model chosen (ADR-0023)."""
    doc = evaluated_design()
    for node in doc["nodes"]:
        if node["componentRef"].startswith("model."):
            node["config"].pop("modelId", None)  # both take the documented default
    client, state, sid, _, _ = online(doc)
    state["provider"] = AnsweringAndJudging(state["provider"], state["judge"])
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["evaluation"]
    assert status["online"] is True and status["judge"]["node"] == "judge" and status["judge"]["selfJudged"] is True
    scores = wait_scores(client, sid, ask(client, sid)["runId"])
    assert {(s["status"], s["selfJudged"]) for s in scores} == {("evaluated", True)}


def test_the_judge_gets_the_previous_turn_of_the_session_as_context(online):
    """ADR-0025: a short reply like "Não" is judged with the agent's proposal before it, which is never stored."""
    doc = evaluated_design()
    doc["nodes"].append({"id": "mem", "componentRef": "memory.session@0.1.0", "config": {}})
    doc["edges"].append(
        {"id": "e-mem", "kind": "dependency", "source": {"node": "mem", "port": "store"}, "target": {"node": "agent", "port": "memory"}}
    )
    client, state, sid, _, _ = online(doc)
    first = ask(client, sid)
    wait_scores(client, sid, first["runId"])
    state["provider"] = ScriptedProvider([Completion("Tudo bem, não marquei.", "fake-chat", 5, 5, "r2")])
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "Não", "sessionId": first["sessionId"], "sessionValues": VALUES})
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["action"]["status"] == "rejected"
    wait_scores(client, sid, second["runId"])
    latest = [q for q in state["judge"].requests if "<<<BEGIN QUESTION>>>\nNão" in q.messages[0].content]
    assert latest and all("<<<BEGIN CONVERSATION BEFORE>>>\nUser: " + QUESTION in q.messages[0].content for q in latest)
    assert all("Agent: " in q.messages[0].content and "Confirma?" in q.messages[0].content for q in latest)
    faith = next(q for q in latest if "factual claims" in q.system)
    assert "<<<BEGIN DID>>>\naction book: declined -> rejected" in faith.messages[0].content


class LockProbe:
    """TEST-ONLY: before each model answer, checks that another connection can take the database's write lock."""

    def __init__(self, answers: Any, path: str) -> None:
        self.answers, self.path = answers, path
        self.free: list[bool] = []

    async def generate(self, request: ChatRequest) -> Completion:
        import sqlite3

        probe = sqlite3.connect(self.path, timeout=0.2)
        try:
            probe.execute("BEGIN IMMEDIATE")
            probe.rollback()
            self.free.append(True)
        except sqlite3.OperationalError:
            self.free.append(False)
        finally:
            probe.close()
        return await self.answers.generate(request)  # type: ignore[no-any-return]


def test_a_request_does_not_hold_the_write_lock_while_the_model_answers(online):
    """The live deadlock: a request kept its session values write open during the model calls, so the online scorer
    waited for it, and the request's next commit waited for the scorer, until a timeout."""
    client, state, sid, _, app = online()
    probe = LockProbe(state["provider"], _sqlite_path(app))
    state["provider"] = probe
    first = ask(client, sid)  # session values written for the first time
    r = client.post(
        f"/runtime/v1/apps/{sid}/invoke",
        json={"question": QUESTION, "sessionId": first["sessionId"], "sessionValues": {**VALUES, "customer_name": "Outro Nome"}},
    )
    assert r.status_code == 200, r.text
    assert probe.free and all(probe.free), probe.free
    wait_scores(client, sid, r.json()["runId"])


def budgeted_design(budget: float, judge_model: str = "fake-judge") -> dict[str, Any]:
    doc = priced_design()
    doc.setdefault("runtime", {})["maxDailyEvaluationCostUsd"] = budget
    next(n for n in doc["nodes"] if n["id"] == "judge")["config"]["modelId"] = judge_model
    return doc


def test_the_daily_evaluation_budget_skips_online_scoring(online):
    """ADR-0026: a priced judge over a spent budget is skipped with daily_cost_budget; an unpriced one cannot be
    checked and is skipped with budget_unverifiable; the run itself is never affected."""
    client, state, sid, _, app = online(budgeted_design(0.0, judge_model="gemini-3.1-flash-lite"))
    judge = state["judge"]
    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: (
        judge if config.get("modelId") == "gemini-3.1-flash-lite" else state["provider"]
    )
    body = ask(client, sid)
    scores = wait_scores(client, sid, body["runId"])
    assert {(s["status"], s["reason"]) for s in scores} == {("skipped", "daily_cost_budget")} and not judge.requests

    client2, state2, sid2, _, _ = online(budgeted_design(5.0))  # fake-judge has no price
    scores = wait_scores(client2, sid2, ask(client2, sid2)["runId"])
    assert {(s["status"], s["reason"]) for s in scores} == {("skipped", "budget_unverifiable")} and not state2["judge"].requests


def test_an_offline_run_over_the_daily_budget_is_refused(online):
    client, _, sid, _, _ = online(budgeted_design(0.0))
    ds = client.post(
        f"/api/v1/stacks/{sid}/eval/datasets", params={"name": "b"}, content=_dataset(), headers={"Content-Type": "application/x-ndjson"}
    ).json()
    r = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": ds["id"], "targets": [{}]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"].startswith(("daily_cost_budget", "budget_unverifiable"))
    # with room left, an unpriced judge still cannot be checked (the dataset has a rubric that needs it)
    client2, _, sid2, _, _ = online(budgeted_design(5.0))
    ds2 = client2.post(
        f"/api/v1/stacks/{sid2}/eval/datasets", params={"name": "b"}, content=_dataset(), headers={"Content-Type": "application/x-ndjson"}
    ).json()
    r2 = client2.post(f"/api/v1/stacks/{sid2}/eval/runs", json={"datasetId": ds2["id"], "targets": [{}]})
    assert r2.status_code == 409 and r2.json()["detail"].startswith("budget_unverifiable") and "fake-judge" in r2.json()["detail"]


def test_the_runs_dashboard_aggregates_stored_numbers_per_day_and_version(online):
    """ADR-0027: every UTC day of the window is present, requests and evaluation turns are never mixed, and each run
    row carries its judge scores."""
    client, _, sid, _, _ = online(priced_design())
    first = ask(client, sid)
    wait_scores(client, sid, first["runId"])
    second = ask(client, sid)
    wait_scores(client, sid, second["runId"])

    d = client.get(f"/api/v1/stacks/{sid}/dashboard", params={"days": 7}).json()
    assert d["source"] == "request" and len(d["daily"]) == 7 and d["window"]["timezone"] == "UTC"
    assert [day["runs"] for day in d["daily"]][:-1] == [0] * 6 and d["daily"][-1]["runs"] == 2
    assert d["daily"][0]["latencyMs"]["p50"] is None  # an empty day is empty, not interpolated
    totals = d["totals"]
    assert totals["runs"] == 2 and totals["failed"] == 0 and totals["coverage"] == {"sampled": 2, "evaluated": 2}
    assert totals["cost"]["usd"] == pytest.approx(first["cost"]["usd"] + second["cost"]["usd"])  # the stored estimates
    assert set(totals["judged"]) == {"faithfulness", "answer_relevance"}
    assert [(v["revision"], v["model"], v["runs"]) for v in d["byVersion"]] == [(1, "gemini-3.5-flash-lite", 2)]
    assert client.get(f"/api/v1/stacks/{sid}/dashboard", params={"source": "eval"}).json()["totals"]["runs"] == 0

    page = client.get(f"/api/v1/stacks/{sid}/runs", params={"limit": 1, "source": "request"}).json()
    row = page["items"][0]
    assert row["id"] == second["runId"] and row["traceId"] and {s["metric"] for s in row["scores"]} == {"faithfulness", "answer_relevance"}
    older = client.get(f"/api/v1/stacks/{sid}/runs", params={"limit": 1, "before": page["nextBefore"]}).json()
    assert [r["id"] for r in older["items"]] == [first["runId"]]
    assert client.get(f"/api/v1/stacks/{sid}/runs", params={"status": "failed"}).json()["items"] == []
    assert client.get(f"/api/v1/stacks/{sid}/runs", params={"revision": 2}).json()["items"] == []
