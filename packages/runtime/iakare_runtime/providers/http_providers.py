"""OpenAI, OpenAI-compatible and Anthropic over their documented REST APIs (verified 2026-12-07, ADR-0009)."""

from __future__ import annotations

from typing import Any

import httpx

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, from_http_status
from iakare_runtime.providers.base import ChatRequest, Completion, ModelInfo

OPENAI_BASE = "https://api.openai.com/v1"
ANTHROPIC_BASE = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2026-10-21"
MAX_RESPONSE_BYTES = 8_000_000


class _HttpProvider:
    name = "http"

    def __init__(self, base_url: str, api_key: str | None, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._transport = transport

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._base!r}, <key redacted>)"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"} if self._key else {}

    async def _request(self, method: str, path: str, *, timeout_s: float, json: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=timeout_s, follow_redirects=False) as client:
                resp = await client.request(method, f"{self._base}{path}", headers=self._headers(), json=json)
        except httpx.TimeoutException:
            raise RuntimeFailure(ErrorCode.timeout, f"{self.name}: request timed out") from None
        except httpx.TransportError:
            raise RuntimeFailure(ErrorCode.unavailable, f"{self.name}: network error") from None
        request_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
        if resp.status_code >= 300:
            raise from_http_status(resp.status_code, self.name, request_id)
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


def _malformed(name: str) -> RuntimeFailure:
    return RuntimeFailure(ErrorCode.internal, f"{name}: malformed response")


class OpenAIProvider(_HttpProvider):
    """OpenAI and OpenAI-compatible servers. OpenAI uses max_completion_tokens (max_tokens is deprecated there);
    compatible servers commonly accept only max_tokens."""

    def __init__(self, base_url: str, api_key: str | None, *, compatible: bool, transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(base_url, api_key, transport=transport)
        self.compatible = compatible
        self.name = "openai-compatible" if compatible else "openai"

    async def generate(self, request: ChatRequest) -> Completion:
        messages = [{"role": "system", "content": request.system}] + [{"role": m.role, "content": m.content} for m in request.messages]
        payload: dict[str, Any] = {"model": request.model, "messages": messages}
        if request.max_output_tokens:
            payload["max_tokens" if self.compatible else "max_completion_tokens"] = request.max_output_tokens
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        body = await self._request("POST", "/chat/completions", timeout_s=request.timeout_s, json=payload)
        try:
            text = body["choices"][0]["message"]["content"]
            usage = body.get("usage") or {}
        except (KeyError, IndexError, TypeError):
            raise _malformed(self.name) from None
        if not isinstance(text, str):
            raise _malformed(self.name)
        return Completion(text, request.model, usage.get("prompt_tokens"), usage.get("completion_tokens"), body["_request_id"])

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
        payload = {
            "model": request.model,
            "max_tokens": request.max_output_tokens or 1024,
            "system": request.system,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        body = await self._request("POST", "/messages", timeout_s=request.timeout_s, json=payload)
        try:
            text = "".join(b["text"] for b in body["content"] if b.get("type") == "text")
            usage = body.get("usage") or {}
        except (KeyError, TypeError):
            raise _malformed(self.name) from None
        return Completion(text, request.model, usage.get("input_tokens"), usage.get("output_tokens"), body["_request_id"])

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        raise RuntimeFailure(ErrorCode.unsupported, "anthropic: no embedding API; choose another embedding provider")

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]:
        body = await self._request("GET", "/models?limit=100", timeout_s=timeout_s)
        try:
            return [ModelInfo(id=str(m["id"]), display_name=m.get("display_name"), purposes=["generate"]) for m in body["data"]]
        except (KeyError, TypeError):
            raise _malformed(self.name) from None
