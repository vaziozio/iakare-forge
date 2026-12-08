"""Contract tests: each adapter against recorded-shape HTTP fixtures (FIXTURE responses, not live provider output).

Shapes follow the official API references verified 2026-12-07 (ADR-0009). Live checks are in tests/live (opt-in).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from typing import Any

import httpx
import httpx2
import pytest

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, sanitize_provider_message
from iakare_runtime.providers.base import ChatMessage, ChatRequest
from iakare_runtime.providers.gemini import GeminiProvider
from iakare_runtime.providers.http_providers import ANTHROPIC_VERSION, AnthropicProvider, OpenAIProvider

REQ = ChatRequest(model="m-1", system="sys", messages=[ChatMessage("user", "hi")], max_output_tokens=50, timeout_s=5)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Recorder:
    def __init__(self, status: int = 200, body: Any = None, *, raise_exc: Exception | None = None, headers: dict[str, str] | None = None):
        self.status, self.body, self.raise_exc, self.headers = status, body, raise_exc, headers or {}
        self.requests: list[Any] = []

    def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        if self.raise_exc:
            raise self.raise_exc
        content = self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
        mod = httpx2 if isinstance(request, httpx2.Request) else httpx
        return mod.Response(self.status, content=content, headers={"content-type": "application/json", **self.headers})

    def sent(self) -> dict[str, Any]:
        return dict(json.loads(self.requests[-1].content))


# ---------------------------------------------------------------- OpenAI / compatible


def openai(rec: Recorder, compatible: bool = False) -> OpenAIProvider:
    return OpenAIProvider("https://api.example.test/v1", "sk-fixture", compatible=compatible, transport=httpx.MockTransport(rec))


def test_openai_generate_maps_request_and_usage():
    rec = Recorder(
        body={
            "choices": [{"message": {"role": "assistant", "content": "hello [1]"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        },
        headers={"x-request-id": "req_1"},
    )
    out = run(openai(rec).generate(REQ))
    sent = rec.sent()
    assert sent["messages"][0] == {"role": "system", "content": "sys"} and sent["max_completion_tokens"] == 50
    assert "max_tokens" not in sent and "temperature" not in sent
    assert rec.requests[-1].headers["authorization"] == "Bearer sk-fixture"
    assert (out.text, out.input_tokens, out.output_tokens, out.provider_request_id) == ("hello [1]", 7, 3, "req_1")


def test_openai_sends_reasoning_effort_only_when_set():
    # OpenAI documents function calling over Chat Completions for some models only with reasoning_effort "none".
    rec = Recorder(body={"choices": [{"message": {"content": "ok"}}]})
    run(openai(rec).generate(dataclasses.replace(REQ, reasoning_effort="none")))
    assert rec.sent()["reasoning_effort"] == "none"
    run(openai(rec).generate(REQ))
    assert "reasoning_effort" not in rec.sent()


def test_openai_compatible_uses_max_tokens_and_optional_key():
    rec = Recorder(body={"choices": [{"message": {"content": "ok"}}]})
    provider = OpenAIProvider("http://local.test:8000/v1", None, compatible=True, transport=httpx.MockTransport(rec))
    out = run(provider.generate(REQ))
    assert rec.sent()["max_tokens"] == 50 and "authorization" not in rec.requests[-1].headers
    assert out.input_tokens is None  # not reported -> unknown, never invented


def test_openai_embeddings_sorted_by_index_with_dimensions():
    rec = Recorder(body={"data": [{"index": 1, "embedding": [0.0, 1.0]}, {"index": 0, "embedding": [1.0, 0.0]}]})
    vectors = run(openai(rec).embed("e-1", ["a", "b"], dimensions=2, timeout_s=5))
    assert vectors == [[1.0, 0.0], [0.0, 1.0]] and rec.sent()["dimensions"] == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, ErrorCode.unauthenticated), (403, ErrorCode.forbidden), (429, ErrorCode.rate_limited), (500, ErrorCode.unavailable)],
)
def test_openai_error_statuses(status, code):
    rec = Recorder(status, {"error": {"message": "secret detail sk-should-not-leak"}})
    with pytest.raises(RuntimeFailure) as exc:
        run(openai(rec).generate(REQ))
    assert exc.value.code == code and "sk-should-not-leak" not in exc.value.message


@pytest.mark.parametrize(
    ("rec", "code"),
    [
        (Recorder(raise_exc=httpx.ReadTimeout("t")), ErrorCode.timeout),
        (Recorder(raise_exc=httpx.ConnectError("c")), ErrorCode.unavailable),
        (Recorder(body=b"<html>not json"), ErrorCode.internal),
        (Recorder(body={"choices": []}), ErrorCode.internal),
        (Recorder(status=302, body={}), ErrorCode.internal),  # redirects are not followed
    ],
)
def test_openai_transport_and_malformed(rec, code):
    with pytest.raises(RuntimeFailure) as exc:
        run(openai(rec).generate(REQ))
    assert exc.value.code == code


# ---------------------------------------------------------------- Anthropic


def anthropic(rec: Recorder) -> AnthropicProvider:
    return AnthropicProvider("sk-ant-fixture", transport=httpx.MockTransport(rec))


def test_anthropic_messages_contract():
    rec = Recorder(
        body={"content": [{"type": "text", "text": "Hi"}], "usage": {"input_tokens": 4, "output_tokens": 1}}, headers={"request-id": "r"}
    )
    out = run(anthropic(rec).generate(REQ))
    req = rec.requests[-1]
    assert req.url.path == "/v1/messages" and req.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert req.headers["authorization"] == "Bearer sk-ant-fixture"
    sent = rec.sent()
    assert sent["system"] == "sys" and sent["max_tokens"] == 50 and "temperature" not in sent
    assert (out.text, out.input_tokens, out.output_tokens, out.provider_request_id) == ("Hi", 4, 1, "r")


def test_anthropic_unsupported_operations_are_explicit():
    rec = Recorder(body={})
    with pytest.raises(RuntimeFailure) as exc:
        run(anthropic(rec).generate(ChatRequest(model="m", system="s", messages=[], temperature=0.2)))
    assert exc.value.code == ErrorCode.unsupported and not rec.requests
    with pytest.raises(RuntimeFailure) as exc:
        run(anthropic(rec).embed("m", ["x"], dimensions=None, timeout_s=1))
    assert exc.value.code == ErrorCode.unsupported


@pytest.mark.parametrize(
    ("status", "code"), [(401, ErrorCode.unauthenticated), (529, ErrorCode.unavailable), (429, ErrorCode.rate_limited)]
)
def test_anthropic_errors(status, code):
    rec = Recorder(status, {"type": "error", "error": {"type": "overloaded_error", "message": "x"}})
    with pytest.raises(RuntimeFailure) as exc:
        run(anthropic(rec).generate(REQ))
    assert exc.value.code == code


# ---------------------------------------------------------------- Gemini (official SDK over a mock httpx2 transport)


def gemini(rec: Recorder) -> GeminiProvider:
    return GeminiProvider("gm-fixture", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(rec)))


def test_gemini_generate_contract():
    rec = Recorder(
        body={
            "candidates": [{"content": {"role": "model", "parts": [{"text": "Answer [1]"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 2},
            "responseId": "resp-1",
        }
    )
    out = run(gemini(rec).generate(REQ))
    req = rec.requests[-1]
    assert req.url.path.endswith("/models/m-1:generateContent")
    assert req.headers["x-goog-api-key"] == "gm-fixture"
    sent = rec.sent()
    assert sent["systemInstruction"]["parts"][0]["text"] == "sys"
    assert sent["generationConfig"]["maxOutputTokens"] == 50
    assert (out.text, out.input_tokens, out.output_tokens, out.provider_request_id) == ("Answer [1]", 11, 2, "resp-1")


def test_gemini_embed_contract():
    rec = Recorder(body={"embeddings": [{"values": [0.1, 0.2]}, {"values": [0.3, 0.4]}]})
    assert run(gemini(rec).embed("e-1", ["a", "b"], dimensions=2, timeout_s=5)) == [[0.1, 0.2], [0.3, 0.4]]
    assert "embed" in rec.requests[-1].url.path.lower()


def test_gemini_embed_count_mismatch_is_an_error():
    rec = Recorder(body={"embeddings": [{"values": [0.1]}]})
    with pytest.raises(RuntimeFailure, match="expected 2"):
        run(gemini(rec).embed("e-1", ["a", "b"], dimensions=None, timeout_s=5))


@pytest.mark.parametrize(
    ("rec", "code"),
    [
        (Recorder(400, {"error": {"code": 400, "message": "API key not valid", "status": "INVALID_ARGUMENT"}}), ErrorCode.unauthenticated),
        (Recorder(400, {"error": {"code": 400, "message": "bad field", "status": "INVALID_ARGUMENT"}}), ErrorCode.invalid_input),
        (Recorder(403, {"error": {"code": 403, "message": "denied", "status": "PERMISSION_DENIED"}}), ErrorCode.forbidden),
        (Recorder(429, {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}), ErrorCode.rate_limited),
        (Recorder(500, {"error": {"code": 500, "message": "x", "status": "INTERNAL"}}), ErrorCode.unavailable),
        (Recorder(raise_exc=httpx2.ReadTimeout("t")), ErrorCode.timeout),
        (Recorder(body={"candidates": []}), ErrorCode.internal),
    ],
)
def test_gemini_errors(rec, code):
    with pytest.raises(RuntimeFailure) as exc:
        run(gemini(rec).generate(REQ))
    assert exc.value.code == code


def test_gemini_list_models_maps_purposes():
    rec = Recorder(
        body={
            "models": [
                {"name": "models/chat-x", "displayName": "Chat X", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/embed-y", "supportedGenerationMethods": ["embedContent"]},
            ]
        }
    )
    models = run(gemini(rec).list_models(timeout_s=5))
    assert [(m.id, m.purposes) for m in models] == [("chat-x", ["generate"]), ("embed-y", ["embed"])]


def test_repr_never_shows_keys():
    assert "fixture" not in repr(gemini(Recorder())) + repr(openai(Recorder())) + repr(anthropic(Recorder()))


# ---------------------------------------------------------------- streaming (server-sent events)


def _sse(*events: Any) -> bytes:
    return b"".join(f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n".encode() for e in events)


async def _collect(stream: Any) -> tuple[list[str], Any]:
    deltas: list[str] = []
    final = None
    async for item in stream:
        if isinstance(item, str):
            deltas.append(item)
        else:
            final = item
    return deltas, final


def test_openai_stream_contract():
    rec = Recorder(
        body=_sse(
            {"id": "c-1", "choices": [{"delta": {"role": "assistant"}}]},
            {"id": "c-1", "choices": [{"delta": {"content": "Hotel "}}]},
            {"id": "c-1", "choices": [{"delta": {"content": "cap [1]"}}]},
            {"id": "c-1", "choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}},
            "[DONE]",
        )
    )
    deltas, final = run(_collect(openai(rec).generate_stream(REQ)))
    sent = rec.sent()
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert deltas == ["Hotel ", "cap [1]"]
    assert (final.text, final.input_tokens, final.output_tokens, final.provider_request_id) == ("Hotel cap [1]", 9, 4, "c-1")


def test_openai_compatible_stream_without_usage_and_errors():
    rec = Recorder(body=_sse({"choices": [{"delta": {"content": "ok"}}]}, "[DONE]"))
    provider = OpenAIProvider("http://local.test:8000/v1", None, compatible=True, transport=httpx.MockTransport(rec))
    deltas, final = run(_collect(provider.generate_stream(REQ)))
    assert rec.sent()["stream_options"] == {"include_usage": True} and deltas == ["ok"] and final.input_tokens is None

    calls: list[dict[str, Any]] = []

    def strict(request: httpx.Request) -> httpx.Response:  # a server that rejects stream_options
        calls.append(json.loads(request.content))
        if "stream_options" in calls[-1]:
            return httpx.Response(400, json={"error": "unknown field"})
        return httpx.Response(200, content=_sse({"choices": [{"delta": {"content": "fine"}}]}, "[DONE]"))

    provider = OpenAIProvider("http://local.test:8000/v1", None, compatible=True, transport=httpx.MockTransport(strict))
    deltas, _ = run(_collect(provider.generate_stream(REQ)))
    assert deltas == ["fine"] and len(calls) == 2 and "stream_options" not in calls[1]
    with pytest.raises(RuntimeFailure) as exc:
        run(_collect(openai(Recorder(status=429, body={})).generate_stream(REQ)))
    assert exc.value.code == ErrorCode.rate_limited
    with pytest.raises(RuntimeFailure) as exc:
        run(_collect(openai(Recorder(body=b"data: {not json\n\n")).generate_stream(REQ)))
    assert exc.value.code == ErrorCode.internal


def test_gemini_stream_contract():
    chunk = {"candidates": [{"content": {"role": "model", "parts": [{"text": "Answer "}]}}], "responseId": "r-1"}
    last = {
        "candidates": [{"content": {"role": "model", "parts": [{"text": "[1]"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 2},
        "responseId": "r-1",
    }
    rec = Recorder(body=_sse(chunk, last), headers={"content-type": "text/event-stream"})
    deltas, final = run(_collect(gemini(rec).generate_stream(REQ)))
    assert rec.requests[-1].url.path.endswith("/models/m-1:streamGenerateContent")
    assert deltas == ["Answer ", "[1]"]
    assert (final.text, final.input_tokens, final.output_tokens, final.provider_request_id) == ("Answer [1]", 11, 2, "r-1")
    with pytest.raises(RuntimeFailure) as exc:
        run(
            _collect(
                gemini(Recorder(status=503, body={"error": {"code": 503, "message": "x", "status": "UNAVAILABLE"}})).generate_stream(REQ)
            )
        )
    assert exc.value.code == ErrorCode.unavailable


# ---------------------------------------------------------------- provider error diagnostics (kept sanitized)


def test_sanitized_provider_message_keeps_field_paths_and_drops_values_keys_and_pii():
    text = (
        "Invalid value at 'contents[3].parts[0].function_response' (TYPE_STRING), \"Maria quer marcar\" "
        "key AIzaSyD-fixture-1234567890 or sk-proj-fixture, phone +55 11 90000-0001, call 'my secret question'"
    )
    out = sanitize_provider_message(text, ("gm-own-key",))
    assert out is not None
    assert "'contents[3].parts[0].function_response'" in out and "TYPE_STRING" in out
    for leaked in ("Maria", "AIzaSyD", "sk-proj", "90000", "secret question"):
        assert leaked not in out
    assert sanitize_provider_message("x " * 400) is not None and len(sanitize_provider_message("x " * 400) or "") <= 300
    assert sanitize_provider_message("leaked gm-own-key here", ("gm-own-key",)) == "leaked [key removed] here"
    assert sanitize_provider_message("unknown name 'Maria'") == "unknown name [value removed]"
    assert sanitize_provider_message(None) is None and sanitize_provider_message("  ") is None


def test_openai_error_keeps_code_and_sanitized_message():
    rec = Recorder(
        400,
        {"error": {"message": "Invalid 'messages[2].tool_call_id': \"call_abc\" sk-fixture", "type": "invalid_request_error"}},
        headers={"x-request-id": "req_9"},
    )
    with pytest.raises(RuntimeFailure) as exc:
        run(openai(rec).generate(REQ))
    failure = exc.value
    assert failure.diagnostics() == {
        "errorCode": "invalid_input",
        "providerStatus": 400,
        "providerCode": "invalid_request_error",
        "providerMessage": "Invalid 'messages[2].tool_call_id': [value removed] [key removed]",  # own key scrubbed
        "providerRequestId": "req_9",
    }


def test_openai_error_without_a_json_body_keeps_only_the_status():
    rec = Recorder(502, b"<html>bad gateway</html>")
    with pytest.raises(RuntimeFailure) as exc:
        run(openai(rec).generate(REQ))
    assert exc.value.diagnostics() == {"errorCode": "unavailable", "providerStatus": 502}


def test_gemini_400_keeps_status_and_message():
    rec = Recorder(
        400,
        {
            "error": {
                "code": 400,
                "message": "Function call is missing a thought_signature in functionCall parts 'contents[4].parts[0]'.",
                "status": "INVALID_ARGUMENT",
            }
        },
    )
    with pytest.raises(RuntimeFailure) as exc:
        run(gemini(rec).generate(REQ))
    d = exc.value.diagnostics()
    assert (d["errorCode"], d["providerStatus"], d["providerCode"]) == ("invalid_input", 400, "INVALID_ARGUMENT")
    assert "'contents[4].parts[0]'" in d["providerMessage"] and "gm-fixture" not in str(d)


@pytest.mark.parametrize(("timeout_s", "header"), [(8.0, "10"), (0.5, "10"), (25.2, "26")])
def test_gemini_server_deadline_is_never_below_the_api_minimum(timeout_s, header):
    # Live 2026-12-08: a run with 8 s left sent X-Server-Timeout 8 and Gemini answered 400 "Minimum allowed deadline is 10s".
    rec = Recorder(body={"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}]})
    run(gemini(rec).generate(dataclasses.replace(REQ, timeout_s=timeout_s)))
    assert rec.requests[-1].headers["x-server-timeout"] == header
