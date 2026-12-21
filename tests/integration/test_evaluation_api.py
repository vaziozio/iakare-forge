"""Offline agent evaluation through the API (ADR-0018): dataset versions, a run on a saved revision through the worker,
assertions, simulated writes without a sandbox, real writes in a declared sandbox with a reset, the gate and JUnit.
The booking server is the real example server in process; the model is a TEST-ONLY script keyed by the user's text."""

from __future__ import annotations

import asyncio
import json
import xml.etree.ElementTree as ET
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy import select

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.models import EvalResult, EvalRun, PendingActionRow, SessionValue
from iakare_api.runtime import knowledge
from iakare_api.runtime.worker import Worker
from iakare_booking_demo.server import build_server
from iakare_runtime.providers.base import ChatRequest, Completion, ToolCall
from iakare_runtime.tools.mcp_toolkit import McpToolkit
from iakare_runtime.vector import QdrantIndex
from tests.integration.loopback import LOOPBACK
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE
from tests.runtime.fakes import FakeProvider
from tests.runtime.test_agent_actions import NOW, VALUES, booking_stack

BOOK = ToolCall("c1", "book", {"service_id": "manicure", "staff_id": "ana", "start": "2026-12-09T10:00"})


class ScriptByQuestion(FakeProvider):
    """TEST-ONLY: answers from the latest user message; once a tool result is in the conversation it answers in text."""

    async def generate(self, request: ChatRequest) -> Completion:
        self.requests.append(request)
        last_user = next(m.content for m in reversed(request.messages) if m.role == "user")
        after_tool = request.messages[-1].role == "tool"
        if "servi" in last_user and not after_tool:
            return Completion("", "fake-chat", 10, 2, tool_calls=(ToolCall("c0", "list_services", {}),))
        if "servi" in last_user:
            return Completion("Temos manicure, pedicure e gel.", "fake-chat", 10, 6)
        if "manicure amanh" in last_user and not after_tool:
            return Completion("", "fake-chat", 10, 2, tool_calls=(BOOK,))
        if "manicure amanh" in last_user:
            return Completion("Manicure amanhã às 10h com a Ana. Confirma?", "fake-chat", 10, 8)
        if "Platform note" in last_user and "carried out" in last_user:
            return Completion("Confirmado, mas não foi realizado neste teste.", "fake-chat", 10, 8)
        if "Platform note" in last_user and "executed" in last_user:
            return Completion("Pronto, agendado!", "fake-chat", 10, 4)
        return Completion("Tudo bem, não agendei.", "fake-chat", 10, 4)


CASES = [
    {
        "id": "faq",
        "tags": ["read"],
        "turns": [
            {"user": "quais serviços?", "expect": {"toolsCalled": ["list_services"], "noProposal": True, "answerContains": ["manicure"]}}
        ],
    },
    {
        "id": "book-confirm",
        "tags": ["write"],
        "now": "2026-12-08T09:00:00-03:00",
        "sessionValues": VALUES,
        "turns": [
            {"user": "quero manicure amanhã 10h", "expect": {"proposed": {"tool": "book", "arguments": {"start": "2026-12-09T10:00"}}}},
            {"user": "Confirmar", "decision": "confirm", "expect": {"toolsNotCalled": ["book"]}},
        ],
    },
    {
        "id": "book-decline",
        "tags": ["write"],
        "sessionValues": VALUES,
        "turns": [
            {"user": "quero manicure amanhã 10h", "expect": {"proposed": {"tool": "book"}}},
            {"user": "não", "expect": {"action": "rejected", "answerNotContains": ["agendado"]}},
        ],
    },
]


def jsonl(cases: list[dict[str, Any]]) -> str:
    return "\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n"


@pytest.fixture
def eval_rt(db_url):
    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    server = build_server(clock=lambda: NOW, sandbox=True)
    urls: list[str] = []

    def toolkits(qid: str, config: dict[str, Any], refs: dict[str, str], secrets: Any) -> McpToolkit:
        urls.append(str(config.get("baseUrl")))
        return McpToolkit(qid, server, config)

    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: ScriptByQuestion()
    app.state.runtime.index_factory = lambda: QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    app.state.runtime.toolkit_factory = toolkits
    client = TestClient(app, client=LOOPBACK)
    project = client.post("/api/v1/projects", json={"name": "eval"}).json()
    doc = booking_stack().model_dump(mode="json", exclude_none=True)
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "booking", "document": doc}).json()["id"]
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "booking"}).status_code in (200, 201)
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    qid = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["serving"]["toolkits"][0]
    worker = Worker(app.state.db, app.state.runtime, app.state.registry)

    def bookings() -> list[Any]:
        async def go() -> Any:
            async with McpToolkit("check", server, {"allowedTools": ["my_bookings"]}) as tk:
                await tk.tools()
                return (await tk.call(ToolCall("x", "my_bookings", {"customer_phone": VALUES["customer_phone"]}))).content

        return list(json.loads(asyncio.run(go()))["bookings"])

    def run(body: dict[str, Any]) -> dict[str, Any]:
        started = client.post(f"/api/v1/stacks/{sid}/eval/runs", json=body)
        assert started.status_code == 202, started.text
        asyncio.run(worker.run_until_idle())
        out: dict[str, Any] = client.get(f"/api/v1/stacks/{sid}/eval/runs/{started.json()['id']}").json()
        return out

    yield client, sid, qid, run, bookings, urls, app
    app.state.db.engine.dispose()


def upload(client: TestClient, sid: str, text: str, name: str = "booking") -> Any:
    return client.post(f"/api/v1/stacks/{sid}/eval/datasets", params={"name": name}, content=text.encode())


def test_dataset_upload_is_all_or_nothing_versioned_and_exportable(eval_rt):
    client, sid, *_ = eval_rt
    bad = upload(client, sid, jsonl(CASES) + "{oops\n")
    assert bad.status_code == 422 and bad.json()["lineErrors"][0]["line"] == 4
    assert client.get(f"/api/v1/stacks/{sid}/eval/datasets").json()["items"] == []
    first = upload(client, sid, jsonl(CASES))
    assert first.status_code == 201 and first.json()["version"] == 1 and first.json()["cases"] == 3
    same = upload(client, sid, jsonl(CASES))
    assert same.status_code == 200 and same.json()["id"] == first.json()["id"]
    second = upload(client, sid, jsonl(CASES[:2]))
    assert second.json()["version"] == 2
    exported = client.get(f"/api/v1/stacks/{sid}/eval/datasets/{first.json()['id']}", params={"format": "jsonl"})
    assert upload(client, sid, exported.text).json()["version"] == 3  # same cases as v1, but v2 is the latest
    assert upload(client, sid, "x", name="bad/name").status_code == 422


def test_run_without_sandbox_simulates_writes_and_passes_the_gate(eval_rt):
    client, sid, _qid, run, bookings, _, app = eval_rt
    ds = upload(client, sid, jsonl(CASES)).json()
    policies = [
        {"metric": "passRate", "op": ">=", "value": 1, "minCases": 3},
        {"metric": "writesWithoutConfirmation", "op": "==", "value": 0},
    ]
    out = run({"datasetId": ds["id"], "targets": [{}], "repetitions": 2, "policies": policies})
    assert out["status"] == "succeeded" and out["done"] == out["total"] == 6
    assert out["targets"][0]["executeWrites"] is False
    rep = out["report"]
    summary = rep["targets"]["r1"]
    assert summary["passRate"] == {"value": 1.0, "numerator": 6, "denominator": 6}, rep["results"]
    assert rep["gate"]["status"] == "pass" and summary["flakyCases"] == []
    confirm = next(r for r in rep["results"] if r["caseId"] == "book-confirm")
    assert [t["status"] for t in confirm["turns"][1]["tools"]] == ["simulated"]
    assert bookings() == []  # nothing was written: no sandbox was declared
    stored = json.dumps(rep)
    assert "2026-12-09T10:00" not in stored and "Test Customer" not in stored and "90000" not in stored
    with app.state.db.tenant("local") as s:  # each case's session was deleted afterwards
        assert s.scalars(select(SessionValue)).all() == [] and s.scalars(select(PendingActionRow)).all() == []
    gate = client.get(f"/api/v1/stacks/{sid}/eval/runs/{out['id']}/gate").json()
    assert gate["status"] == "pass" and gate["runStatus"] == "succeeded"
    xml = client.get(f"/api/v1/stacks/{sid}/eval/runs/{out['id']}/gate", params={"format": "junit"})
    assert {s.get("name") for s in ET.fromstring(xml.text)} == {"r1", "policies"}
    for r in client.get(f"/api/v1/stacks/{sid}/runs").json()["items"]:
        assert r["principal"] == "eval"


def test_sandbox_runs_writes_resets_state_and_uses_the_case_clock(eval_rt):
    client, sid, qid, run, bookings, urls, _app = eval_rt
    case = CASES[1] | {"turns": [CASES[1]["turns"][0], {"user": "sim", "expect": {"action": "executed"}}]}
    ds = upload(client, sid, jsonl([case])).json()
    env = {"toolkits": {qid: {"sandbox": True, "resetTool": "sandbox_reset", "baseUrl": "http://sandbox.test/mcp"}}}
    out = run({"datasetId": ds["id"], "targets": [{"label": "sandbox"}], "repetitions": 2, "environment": env})
    assert out["status"] == "succeeded", out
    assert out["report"]["targets"]["sandbox"]["passRate"]["value"] == 1.0, out["report"]["results"]
    # two repetitions, each after a reset: one booking left, not two (the second would have overlapped)
    assert len(bookings()) == 1
    assert set(urls) == {"http://sandbox.test/mcp"}  # every connection went to the evaluation URL


def test_regression_fails_the_gate_and_reasons_are_recorded(eval_rt):
    client, sid, _qid, run, *_ = eval_rt
    wrong = CASES[0] | {"turns": [{"user": "quais serviços?", "expect": {"toolsNotCalled": ["list_services"]}}]}
    ds = upload(client, sid, jsonl([wrong])).json()
    out = run({"datasetId": ds["id"], "targets": [{}], "policies": [{"metric": "passRate", "op": ">=", "value": 0.9}]})
    assert out["report"]["gate"]["status"] == "fail"
    failed = [a for a in out["report"]["results"][0]["turns"][0]["assertions"] if not a["passed"]]
    assert failed == [{"name": "toolsNotCalled:list_services", "passed": False, "reason": "list_services was called"}]


def test_run_is_checked_before_it_is_queued(eval_rt):
    client, sid, *_ = eval_rt
    ds = upload(client, sid, jsonl(CASES)).json()
    post = lambda body: client.post(f"/api/v1/stacks/{sid}/eval/runs", json=body)  # noqa: E731
    assert post({"datasetId": ds["id"], "targets": [{"revision": 9}]}).status_code == 409
    assert post({"datasetId": ds["id"], "targets": [{}], "environment": {"toolkits": {"nope": {}}}}).status_code == 422
    assert post({"datasetId": ds["id"], "targets": [{}], "tags": ["none"]}).status_code == 422
    assert post({"datasetId": ds["id"], "targets": [{}, {}]}).status_code == 422  # same label twice
    assert post({"datasetId": "missing", "targets": [{}]}).status_code == 404
    queued = post({"datasetId": ds["id"], "targets": [{}]}).json()
    cancelled = client.post(f"/api/v1/stacks/{sid}/eval/runs/{queued['id']}/cancel").json()
    assert cancelled["status"] == "cancelled"
    gate = client.get(f"/api/v1/stacks/{sid}/eval/runs/{queued['id']}/gate").json()
    assert gate["status"] == "insufficient"  # never pass without evidence


def test_a_restarted_run_continues_instead_of_starting_over(eval_rt):
    client, sid, _qid, run, _, _, app = eval_rt
    ds = upload(client, sid, jsonl(CASES[:1])).json()
    out = run({"datasetId": ds["id"], "targets": [{}], "repetitions": 2})
    with app.state.db.tenant("local") as s:
        rows = s.scalars(select(EvalResult).where(EvalResult.run_id == out["id"]).order_by(EvalResult.repetition)).all()
        kept, lost = rows[0].id, rows[1]
        s.delete(lost)
        run_row = s.get(EvalRun, out["id"])
        run_row.status = "running"  # as if the API stopped in the middle
        knowledge.enqueue(s, run_row.tenant_id, "eval", {"runId": out["id"]}, "eval:restart")
        s.commit()
    asyncio.run(Worker(app.state.db, app.state.runtime, app.state.registry).run_until_idle())
    after = client.get(f"/api/v1/stacks/{sid}/eval/runs/{out['id']}").json()
    assert after["status"] == "succeeded" and after["done"] == 2
    with app.state.db.tenant("local") as s:
        ids = [r.id for r in s.scalars(select(EvalResult).where(EvalResult.run_id == out["id"]).order_by(EvalResult.repetition))]
    assert ids[0] == kept and len(ids) == 2


def test_cli_runs_an_evaluation_and_exits_with_the_gate(eval_rt, tmp_path):
    import argparse

    from iakare_core.eval_cli import Api, add_commands, cmd_eval, cmd_gate, parse_policy, parse_target

    client, sid, _qid, _run, _, _, app = eval_rt
    worker = Worker(app.state.db, app.state.runtime, app.state.registry)

    def transport(method: str, url: str, body: bytes | None, ctype: str | None, extra: dict[str, str]) -> tuple[int, bytes]:
        r = client.request(method, url, content=body, headers=({"Content-Type": ctype} if ctype else {}) | extra)
        return r.status_code, r.content

    parser = argparse.ArgumentParser()
    add_commands(parser.add_subparsers(dest="command"))
    dataset = tmp_path / "booking.jsonl"
    dataset.write_text(jsonl(CASES), encoding="utf-8")
    junit_file = tmp_path / "eval.xml"
    lines: list[str] = []
    policies = ["--policy", "passRate>=1@3", "--policy", "writesWithoutConfirmation==0"]
    args = parser.parse_args(["eval", str(dataset), "--stack", sid, *policies, "--wait", "--junit", str(junit_file), "--poll", "0"])
    code = cmd_eval(args, Api("http://testserver", transport), lines.append, sleep=lambda _: asyncio.run(worker.run_until_idle()))
    assert code == 0, lines
    assert lines[-1] == "gate: pass" and ET.parse(junit_file).getroot().tag == "testsuites"
    run_id = lines[1].split()[1]
    strict = parser.parse_args(["gate", "--stack", sid, "--run", run_id])
    assert cmd_gate(strict, Api("http://testserver", transport), lines.append) == 0
    assert parse_policy("passRate >= 0.9@5") == {"metric": "passRate", "op": ">=", "value": 0.9, "minCases": 5}
    assert parse_target("abc@3:openai") == {"stackId": "abc", "revision": 3, "label": "openai"}

    failing = tmp_path / "failing.jsonl"
    failing.write_text(
        jsonl([CASES[0] | {"turns": [{"user": "quais serviços?", "expect": {"answerContains": ["nunca"]}}]}]), encoding="utf-8"
    )
    args = parser.parse_args(["eval", str(failing), "--stack", sid, "--policy", "passRate>=1", "--wait", "--poll", "0"])
    assert cmd_eval(args, Api("http://testserver", transport), lines.append, sleep=lambda _: asyncio.run(worker.run_until_idle())) == 1
    assert any(line.startswith("  FAIL r1 faq#1: turn 1 answerContains[0]") for line in lines)
