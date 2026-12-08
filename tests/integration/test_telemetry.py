"""Run traces as OpenTelemetry (ADR-0019): same steps as the run, trace id = run id, correlation id linked, GenAI
attributes, and no question, answer, tool argument, result, session id or principal exported."""

from __future__ import annotations

import json
from typing import Any

import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from iakare_api.runtime.telemetry import RunTraces, attributes, parse_headers
from iakare_runtime.errors import from_http_status
from iakare_runtime.providers.base import Completion
from tests.integration.test_actions_api import DONE, booking_rt  # noqa: F401 - fixture
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_agent_actions import VALUES

SECRET_WORDS = ("amanhã 10h com a Ana", "90000", "Test Customer", "2026-12-09T10:00", "Pronto, agendado", "Confirma?")


@pytest.fixture
def traced(booking_rt):  # noqa: F811 - pytest fixture injection
    client, state, sid, _bookings, app = booking_rt
    exporter = InMemorySpanExporter()
    app.state.runtime.traces = RunTraces(SimpleSpanProcessor(exporter))
    yield client, state, sid, exporter, app


def dump(spans: Any) -> str:
    return json.dumps([{"name": s.name, "attributes": dict(s.attributes or {})} for s in spans], ensure_ascii=False, default=str)


def test_a_run_becomes_one_trace_with_the_same_steps_and_no_payload(traced):
    client, state, sid, exporter, _ = traced
    r = client.post(
        f"/runtime/v1/apps/{sid}/invoke",
        json={"question": "amanhã 10h com a Ana", "sessionValues": VALUES},
        headers={"X-Request-ID": "req-trace-0001"},
    )
    body = r.json()
    spans = exporter.get_finished_spans()
    root = next(s for s in spans if s.parent is None)
    assert f"{root.context.trace_id:032x}" == body["traceId"] == body["runId"].replace("-", "")
    assert {s.context.trace_id for s in spans} == {root.context.trace_id}
    attrs = dict(root.attributes or {})
    assert attrs["gen_ai.operation.name"] == "invoke_agent" and attrs["iakare.run.id"] == body["runId"]
    assert attrs["iakare.correlation_id"] == "req-trace-0001" and attrs["gen_ai.usage.input_tokens"] == body["usage"]["inputTokens"]
    steps = [s.attributes["iakare.step.name"] for s in spans if s.parent is not None]  # type: ignore[index]
    assert steps == [span["name"] for span in body["spans"]]
    chat = next(s for s in spans if s.name.startswith("chat "))
    assert chat.attributes["gen_ai.operation.name"] == "chat" and chat.attributes["gen_ai.request.model"] == "fake-chat"  # type: ignore[index]
    assert chat.start_time >= root.start_time and chat.end_time <= root.end_time  # type: ignore[operator]

    state["provider"] = ScriptedProvider(DONE)
    exporter.clear()
    done = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "sim", "sessionId": body["sessionId"]}).json()
    assert done["action"]["status"] == "executed"
    executed = [s for s in exporter.get_finished_spans() if s.name == "execute_tool book"]
    assert len(executed) == 1 and executed[0].attributes["gen_ai.tool.name"] == "book"  # type: ignore[index]

    everything = dump(spans) + dump(exporter.get_finished_spans())
    for word in (*SECRET_WORDS, body["sessionId"]):
        assert word not in everything, word
    assert "local-user" not in everything  # the principal is not exported either


def test_a_failed_run_is_exported_with_its_error(traced):
    client, state, sid, exporter, _ = traced
    state["provider"] = ScriptedProvider([])

    async def fail(request: Any) -> Completion:
        raise from_http_status(503, "gemini", "req-9", code="UNAVAILABLE", message="overloaded 'secret value'")

    state["provider"].generate = fail
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "amanhã 10h com a Ana", "sessionValues": VALUES})
    assert r.status_code == 503
    spans = exporter.get_finished_spans()
    root = next(s for s in spans if s.parent is None)
    assert root.status.status_code == StatusCode.ERROR and root.attributes["error.type"] == "unavailable"  # type: ignore[index]
    chat = next(s for s in spans if s.name.startswith("chat"))
    assert chat.attributes["iakare.provider.status"] == 503 and chat.attributes["iakare.provider.code"] == "UNAVAILABLE"  # type: ignore[index]
    assert "overloaded" not in dump(spans)  # the provider message stays in the API log


def test_without_an_endpoint_nothing_is_set_up(booking_rt):  # noqa: F811
    _, _, _, _, app = booking_rt
    assert app.state.runtime.traces is None


def test_allowlist_drops_unknown_and_unsafe_values() -> None:
    step = {
        "attributes": {
            "tool": "book",
            "reason": "arguments do not match the tool schema: '+55 11 90000' is not valid",
            "arguments": {"phone": "+55"},
            "redactions": {"phone": 2, "bad key!": 1},
            "firstFailure": {"errorCode": "unavailable", "providerMessage": "x"},
            "offered": ["list_services", "book"],
        }
    }
    out = attributes(step)
    assert out == {
        "gen_ai.tool.name": "book",
        "iakare.redactions.phone": 2,
        "iakare.first_failure.type": "unavailable",
        "iakare.tools.offered_names": ["list_services", "book"],
    }
    assert parse_headers("Authorization=Basic YWJj==,x-langfuse-ingestion-version=4") == {
        "Authorization": "Basic YWJj==",
        "x-langfuse-ingestion-version": "4",
    }


def test_chat_and_embeddings_keep_their_own_vendor() -> None:
    from types import SimpleNamespace

    exporter = InMemorySpanExporter()
    traces = RunTraces(SimpleSpanProcessor(exporter))
    run = SimpleNamespace(
        id="6f1c2d3e-4b5a-4c6d-8e7f-0123456789ab",
        stack_id="s",
        revision=1,
        status="succeeded",
        citations=0,
        model="gpt-x",
        input_tokens=None,
        output_tokens=None,
        error_code=None,
        latency_ms=20.0,
    )
    steps = [
        {"name": "embed.query", "start_ms": 0, "duration_ms": 5},
        {"name": "model.generate", "start_ms": 6, "duration_ms": 10, "attributes": {"model": "gpt-x"}},
        {"name": "custom.unknown", "start_ms": 17, "duration_ms": 1, "status": "timeout"},
    ]
    assert traces.export(run, steps, started_ns=1_000_000_000, provider="openai", agent="agent", embed_provider="gemini") == run.id.replace(
        "-", ""
    )
    by_name = {s.name: s for s in exporter.get_finished_spans()}
    assert by_name["embeddings"].attributes["gen_ai.provider.name"] == "gcp.gemini"  # type: ignore[index]
    assert by_name["chat gpt-x"].attributes["gen_ai.provider.name"] == "openai"  # type: ignore[index]
    unknown = by_name["iakare.custom.unknown"]
    assert unknown.status.status_code == StatusCode.ERROR and unknown.attributes["error.type"] == "timeout"  # type: ignore[index]
    compatible = RunTraces(SimpleSpanProcessor(InMemorySpanExporter()))
    assert compatible.export(run, steps, started_ns=0, provider="openai-compatible", agent=None)  # no vendor name, no error
