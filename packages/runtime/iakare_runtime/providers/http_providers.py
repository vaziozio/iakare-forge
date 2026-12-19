"""OpenAI, OpenAI-compatible and Anthropic over their documented REST APIs (verified 2026-12-07, ADR-0009)."""

from __future__ import annotations

import json as jsonlib
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, from_http_status
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Completion, ModelInfo, ToolCall
from iakare_runtime.tls import client_tls

OPENAI_BASE = "https://api.openai.com/v1"
ANTHROPIC_BASE = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2026-10-21"
MAX_RESPONSE_BYTES = 8_000_000


class _HttpProvider:
    name = "http"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        connect: Callable[[], httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        """`connect` makes the transport of each client: a user-supplied endpoint connects to a checked address only."""
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._transport = transport
        self._connect = connect

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._base!r}, <key redacted>)"

    def _client(self, timeout_s: float) -> httpx.AsyncClient:
        transport = self._transport or (self._connect() if self._connect else None)
        return httpx.AsyncClient(transport=transport, timeout=timeout_s, follow_redirects=False, verify=client_tls())

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    async def _request(self, method: str, path: str, *, timeout_s: float, json: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            async with self._client(timeout_s) as client:
                resp = await client.request(method, f"{self._base}{path}", headers=self._headers(), json=json)
        except httpx.TimeoutException:
            raise RuntimeFailure(ErrorCode.timeout, f"{self.name}: request timed out") from None
        except httpx.TransportError:
            raise RuntimeFailure(ErrorCode.unavailable, f"{self.name}: network error") from None
        request_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
        if resp.status_code >= 300:
            raise _status_failure(resp.status_code, self.name, request_id, resp.content, self._key)
        if len(resp.content) > MAX_RESPONSE_BYTES:
            raise RuntimeFailure(ErrorCode.internal, f"{self.name}: response too large")
        try:
            body = resp.json()
        except ValueError:
            raise RuntimeFailure(ErrorCode.internal, f"{self.name}: malformed response (not JSON)") from None
        if not isinstance(body, dict):
            raise RuntimeFailure(ErrorCode.internal, f"{self.name}: malformed response")
        body["_request_id"] = request_id
        return body

    async def _sse(self, path: str, *, timeout_s: float, json: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        """POST and yield the JSON object of each server-sent `data:` line until `[DONE]` or the end of the stream."""
        received = 0
        try:
            async with (
                self._client(timeout_s) as client,
                client.stream("POST", f"{self._base}{path}", headers=self._headers(), json=json) as resp,
            ):
                if resp.status_code >= 300:
                    body = await resp.aread()
                    request_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
                    raise _status_failure(resp.status_code, self.name, request_id, body, self._key)
                async for line in resp.aiter_lines():
                    received += len(line)
                    if received > MAX_RESPONSE_BYTES:
                        raise RuntimeFailure(ErrorCode.internal, f"{self.name}: response too large")
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        event = jsonlib.loads(data)
                    except ValueError:
                        raise RuntimeFailure(ErrorCode.internal, f"{self.name}: malformed stream event") from None
                    if isinstance(event, dict):
                        yield event
        except httpx.TimeoutException:
            raise RuntimeFailure(ErrorCode.timeout, f"{self.name}: request timed out") from None
        except httpx.TransportError:
            raise RuntimeFailure(ErrorCode.unavailable, f"{self.name}: network error") from None


MAX_ERROR_BODY_BYTES = 16_000


def _status_failure(status: int, name: str, request_id: str | None, body: bytes, key: str | None) -> RuntimeFailure:
    """OpenAI ({"error": {"message", "type", "code"}}), Anthropic ({"error": {"type", "message"}}) and most compatible
    servers share this error shape; the code and a sanitized message are kept for diagnosis."""
    code: object = None
    message: object = None
    if len(body) <= MAX_ERROR_BODY_BYTES:
        try:
            parsed = jsonlib.loads(body or b"null")
        except ValueError:
            parsed = None
        error = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(error, dict):
            code = error.get("code") if isinstance(error.get("code"), str) else error.get("type")
            message = error.get("message")
        elif isinstance(error, str):
            message = error
    return from_http_status(status, name, request_id, code=code, message=message, secrets=(key,) if key else ())


class _RejectedOption(Exception):
    """A compatible server rejected stream_options (400/422)."""


def _malformed(name: str) -> RuntimeFailure:
    return RuntimeFailure(ErrorCode.internal, f"{name}: malformed response")


def _json_args(raw: Any) -> dict[str, Any] | None:
    """Tool arguments arrive as a JSON string (OpenAI) or an object (Anthropic); anything else is invalid (None)."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = jsonlib.loads(raw or "{}")
        except ValueError:
            return None
        return value if isinstance(value, dict) else None
    return None


def _openai_message(m: ChatMessage) -> dict[str, Any]:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
    out: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        out["content"] = m.content or None
        out["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": jsonlib.dumps(c.arguments or {})}}
            for c in m.tool_calls
        ]
    return out


class OpenAIProvider(_HttpProvider):
    """OpenAI and OpenAI-compatible servers. OpenAI uses max_completion_tokens (max_tokens is deprecated there);
    compatible servers commonly accept only max_tokens."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        *,
        compatible: bool,
        transport: httpx.AsyncBaseTransport | None = None,
        connect: Callable[[], httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        super().__init__(base_url, api_key, transport=transport, connect=connect)
        self.compatible = compatible
        self.name = "openai-compatible" if compatible else "openai"

    def _chat_payload(self, request: ChatRequest) -> dict[str, Any]:
        messages = [{"role": "system", "content": request.system}] + [_openai_message(m) for m in request.messages]
        payload: dict[str, Any] = {"model": request.model, "messages": messages}
        if request.tools:
            # tool_choice is left out: "auto" is the default with tools, and Ollama does not accept the field.
            payload["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in request.tools
            ]
        if request.max_output_tokens:
            payload["max_tokens" if self.compatible else "max_completion_tokens"] = request.max_output_tokens
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.reasoning_effort:
            payload["reasoning_effort"] = request.reasoning_effort
        if request.json_output:
            payload["response_format"] = {"type": "json_object"}  # JSON mode; the prompt must also ask for JSON
        return payload

    async def generate_stream(self, request: ChatRequest) -> AsyncIterator[str | Completion]:
        # Usage arrives in the last chunk with stream_options (OpenAI; also Ollama, checked live). A compatible server
        # that rejects the option is retried once without it, before any text has been produced.
        payload = self._chat_payload(request) | {"stream": True, "stream_options": {"include_usage": True}}
        try:
            async for item in self._stream_chat(request, payload):
                yield item
        except _RejectedOption:
            payload.pop("stream_options")
            async for item in self._stream_chat(request, payload):
                yield item

    async def _stream_chat(self, request: ChatRequest, payload: dict[str, Any]) -> AsyncIterator[str | Completion]:
        parts: list[str] = []
        usage: dict[str, Any] = {}
        request_id: str | None = None
        try:
            async for event in self._sse("/chat/completions", timeout_s=request.timeout_s, json=payload):
                request_id = request_id or event.get("id")
                usage = event.get("usage") or usage
                for choice in event.get("choices") or []:
                    delta = (choice.get("delta") or {}).get("content")
                    if isinstance(delta, str) and delta:
                        parts.append(delta)
                        yield delta
        except RuntimeFailure as exc:
            if self.compatible and not parts and "stream_options" in payload and exc.code == ErrorCode.invalid_input:
                raise _RejectedOption from None
            raise
        yield Completion("".join(parts), request.model, usage.get("prompt_tokens"), usage.get("completion_tokens"), request_id)

    async def generate(self, request: ChatRequest) -> Completion:
        payload = self._chat_payload(request)
        body = await self._request("POST", "/chat/completions", timeout_s=request.timeout_s, json=payload)
        try:
            message = body["choices"][0]["message"]
            text = message.get("content") or ""
            usage = body.get("usage") or {}
            calls = tuple(
                ToolCall(str(c["id"]), str(c["function"]["name"]), _json_args(c["function"].get("arguments")))
                for c in (message.get("tool_calls") or [])
            )
        except (KeyError, IndexError, TypeError, AttributeError):
            raise _malformed(self.name) from None
        if not isinstance(text, str):
            raise _malformed(self.name)
        return Completion(
            text, request.model, usage.get("prompt_tokens"), usage.get("completion_tokens"), body["_request_id"], tool_calls=calls
        )

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        payload: dict[str, Any] = {"model": model, "input": texts}
        if dimensions:
            payload["dimensions"] = dimensions
        body = await self._request("POST", "/embeddings", timeout_s=timeout_s, json=payload)
        try:
            data = sorted(body["data"], key=lambda d: d["index"])
            vectors = [list(map(float, d["embedding"])) for d in data]
        except (KeyError, TypeError, ValueError):
            raise _malformed(self.name) from None
        if len(vectors) != len(texts):
            raise RuntimeFailure(ErrorCode.internal, f"{self.name}: expected {len(texts)} embeddings, got {len(vectors)}")
        return vectors

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]:
        body = await self._request("GET", "/models", timeout_s=timeout_s)
        try:
            return [ModelInfo(id=str(m["id"]), purposes=["unknown"]) for m in body["data"]]
        except (KeyError, TypeError):
            raise _malformed(self.name) from None


class AnthropicProvider(_HttpProvider):
    name = "anthropic"

    def __init__(self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(ANTHROPIC_BASE, api_key, transport=transport)

    def _headers(self) -> dict[str, str]:
        return {**super()._headers(), "anthropic-version": ANTHROPIC_VERSION}

    async def generate(self, request: ChatRequest) -> Completion:
        if request.temperature is not None:
            # anthropic-version 2026-10-21 removed temperature/top_p/top_k (400 on every model).
            raise RuntimeFailure(ErrorCode.unsupported, "anthropic: temperature is not supported by API version 2026-10-21; unset it")
        payload: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_output_tokens or 1024,
            "system": request.system,
            "messages": _anthropic_messages(request.messages),
        }
        if request.tools:
            payload["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in request.tools]
        body = await self._request("POST", "/messages", timeout_s=request.timeout_s, json=payload)
        try:
            blocks = list(body["content"])
            text = "".join(b["text"] for b in blocks if b.get("type") == "text")
            calls = tuple(ToolCall(str(b["id"]), str(b["name"]), _json_args(b.get("input"))) for b in blocks if b.get("type") == "tool_use")
            usage = body.get("usage") or {}
        except (KeyError, TypeError):
            raise _malformed(self.name) from None
        return Completion(
            text, request.model, usage.get("input_tokens"), usage.get("output_tokens"), body["_request_id"], tool_calls=calls, raw=blocks
        )

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        raise RuntimeFailure(ErrorCode.unsupported, "anthropic: no embedding API; choose another embedding provider")

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]:
        body = await self._request("GET", "/models?limit=100", timeout_s=timeout_s)
        try:
            return [ModelInfo(id=str(m["id"]), display_name=m.get("display_name"), purposes=["generate"]) for m in body["data"]]
        except (KeyError, TypeError):
            raise _malformed(self.name) from None


def _anthropic_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """Assistant turns with tool calls are echoed with their content blocks; consecutive tool results are grouped
    into one user turn of tool_result blocks (Messages API tool use, verified 2026-12-07)."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content, "is_error": m.is_error}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m.role == "assistant" and m.tool_calls:
            blocks = m.raw if isinstance(m.raw, list) else [{"type": "text", "text": m.content}] if m.content else []
            if not isinstance(m.raw, list):
                blocks = blocks + [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments or {}} for c in m.tool_calls]
            out.append({"role": "assistant", "content": blocks})
        else:
            out.append({"role": m.role, "content": m.content})
    return out
