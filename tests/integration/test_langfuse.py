"""Langfuse export (ADR-0040): observation types and per-call cost on the trace, a session pseudonym, the question and
answer only when the operator opted in (PII-redacted, cut), never tool arguments or results; scores written back
through the Scores API, idempotently, off the request path."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from iakare_api.runtime.telemetry import (
    CONTENT_MAX_CHARS,
    LangfuseScores,
    RunTraces,
    TraceSinks,
    redacted_content,
    root_span_id,
    session_pseudonym,
)
from tests.integration.test_actions_api import booking_rt  # noqa: F401 - fixture
from tests.runtime.test_agent_actions import VALUES

QUESTION = "quais serviços? meu e-mail é maria.silva@example.com e telefone +55 11 98765-4321"


def _scores(handler: Any) -> LangfuseScores:
    return LangfuseScores(
        "http://lf.test", "pk-lf-x", "sk-lf-x", client=httpx.Client(base_url="http://lf.test", transport=httpx.MockTransport(handler))
    )


@pytest.fixture
def langfuse(booking_rt):  # noqa: F811 - pytest fixture injection
    client, _state, sid, _bookings, app = booking_rt
    plain, lf = InMemorySpanExporter(), InMemorySpanExporter()
    rt = app.state.runtime
    rt.traces = TraceSinks([RunTraces(SimpleSpanProcessor(plain)), RunTraces(SimpleSpanProcessor(lf), langfuse=True)])
    rt.session_key = b"k" * 32
    yield client, sid, plain, lf, app


def _attrs(span: Any) -> dict[str, Any]:
    return dict(span.attributes or {})


def test_langfuse_gets_types_and_a_pseudonym_but_no_content_unless_opted_in(langfuse):
    client, sid, plain, lf, app = langfuse
    assert app.state.runtime.settings.langfuse_content == "none"
    body = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": QUESTION, "sessionValues": VALUES}).json()
    spans = lf.get_finished_spans()
    root = next(s for s in spans if s.parent is None)
    attrs = _attrs(root)
    assert attrs["langfuse.observation.type"] == "agent" and "langfuse.observation.input" not in attrs
    assert attrs["langfuse.session.id"] == session_pseudonym(b"k" * 32, sid, body["sessionId"])
    assert body["sessionId"] not in json.dumps([_attrs(s) for s in spans], default=str)
    types = {_attrs(s)["iakare.step.name"]: _attrs(s)["langfuse.observation.type"] for s in spans if s.parent is not None}
    assert types["model.generate"] == "generation", types
    assert set(types.values()) <= {"generation", "tool", "retriever", "embedding", "guardrail", "span"}
    chat = next(s for s in spans if _attrs(s).get("iakare.step.name") == "model.generate")
    assert _attrs(chat)["langfuse.observation.model.name"] == "fake-chat"
    # The plain OTLP exporter (Jaeger) gets none of it.
    assert not any(k.startswith("langfuse.") for s in plain.get_finished_spans() for k in _attrs(s))


def test_opted_in_content_is_redacted_and_tool_payloads_never_leave(langfuse):
    client, sid, _plain, lf, app = langfuse
    app.state.runtime.settings.langfuse_content = "redacted"
    try:
        body = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": QUESTION, "sessionValues": VALUES}).json()
    finally:
        app.state.runtime.settings.langfuse_content = "none"
    spans = lf.get_finished_spans()
    root = _attrs(next(s for s in spans if s.parent is None))
    sent = json.loads(root["langfuse.observation.input"])
    assert "maria.silva@example.com" not in sent and "98765-4321" not in sent and "[redacted email]" in sent
    assert json.loads(root["langfuse.observation.output"]) == redacted_content("", body["answer"]).answer
    everything = json.dumps([_attrs(s) for s in spans], ensure_ascii=False, default=str)
    assert VALUES["customer_phone"] not in everything  # a bound tool argument (session value) is never exported
    assert all("langfuse.observation.input" not in _attrs(s) for s in spans if s.parent is not None)


def test_content_is_cut_and_redaction_does_not_depend_on_the_design():
    long = "a" * (CONTENT_MAX_CHARS + 500)
    content = redacted_content(long + " joao@example.org", None)
    assert len(content.question) == CONTENT_MAX_CHARS and content.answer is None
    assert "joao@example.org" not in redacted_content("joao@example.org", "ok").question


def test_scores_are_written_back_idempotently_on_the_runs_trace():
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/public/scores" and request.headers["Authorization"].startswith("Basic ")
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"id": sent[-1]["id"]})

    run_id = str(uuid.uuid4())
    scores = [
        {
            "metric": "faithfulness",
            "source": "online",
            "status": "evaluated",
            "score": 0.5,
            "label": "1/2 supported",
            "judgeModel": "gpt-6.1-terra",
            "promptVersion": "judge-v3",
        },
        {"metric": "answer_relevance", "source": "online", "status": "skipped", "score": None, "label": None},
        {"metric": "faithfulness", "source": "offline", "status": "evaluated", "score": 1.0, "label": "2/2 supported", "evalRunId": "e1"},
    ]
    sink = _scores(handler)
    sink.submit(run_id, scores)
    sink.submit(run_id, scores)  # sent again: same ids, so Langfuse overwrites instead of duplicating
    sink.shutdown()
    assert len(sent) == 4 and len({b["id"] for b in sent}) == 2
    first = sent[0]
    assert first["traceId"] == run_id.replace("-", "") and first["observationId"] == format(root_span_id(run_id), "016x")
    assert first["name"] == "faithfulness" and first["value"] == 0.5 and first["dataType"] == "NUMERIC"
    assert first["comment"] == "online; judge gpt-6.1-terra; judge-v3; 1/2 supported"


def test_score_writes_retry_transient_failures_and_give_up_on_others(monkeypatch):
    monkeypatch.setattr("iakare_api.runtime.telemetry.time.sleep", lambda s: None)
    calls: list[int] = []
    replies = iter([httpx.Response(503), httpx.Response(429), httpx.Response(200, json={})])

    def flaky(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return next(replies)

    body = LangfuseScores.bodies(str(uuid.uuid4()), [{"metric": "m", "source": "online", "status": "evaluated", "score": 1.0}])[0]
    assert _scores(flaky)._post(body) is True and len(calls) == 3

    calls.clear()
    assert _scores(lambda r: (calls.append(1), httpx.Response(400))[1])._post(body) is False and len(calls) == 1

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert _scores(down)._post(body) is False
    assert "sk-lf" not in repr(_scores(down))
