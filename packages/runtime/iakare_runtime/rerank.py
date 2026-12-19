"""Cross-encoder reranking over HTTP (ADR-0038): Hugging Face Text Embeddings Inference (TEI) `POST /rerank`.

Request `{"query": str, "texts": [str], "truncate": true}`, answer a list of `{"index": int, "score": float}`
(TEI docs/openapi.json, verified 2026-12-12, TEI 1.10, Apache-2.0). The endpoint passes the SSRF guard before every
request, redirects are not followed and the reply size is capped. Passages are cut to `maxPassageChars` before they
are sent; the server truncates to its model's window as well.
"""

from __future__ import annotations

from typing import Any

import httpx

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, sanitize_provider_message
from iakare_runtime.netguard import DEFAULT_ALLOWED_PORTS, Resolver, check_endpoint, system_resolver
from iakare_runtime.pinning import guarded_transport

DEFAULT_TIMEOUT_MS = 5000
DEFAULT_MAX_PASSAGE_CHARS = 2000
MAX_TEXTS = 100
MAX_REPLY_BYTES = 256 * 1024


class TeiReranker:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        max_passage_chars: int = DEFAULT_MAX_PASSAGE_CHARS,
        allow_private_endpoints: bool = False,
        allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url
        self._token = token
        self.timeout_s = timeout_ms / 1000
        self.max_passage_chars = max_passage_chars
        self._allow_private = allow_private_endpoints
        self._ports = allowed_ports
        self._resolver = resolver
        self._transport = transport

    def __repr__(self) -> str:
        return f"TeiReranker({self.base_url!r}, <token redacted>)"

    def _url(self, path: str) -> str:
        base = check_endpoint(self.base_url, allow_private=self._allow_private, allowed_ports=self._ports, resolver=self._resolver)
        return base.rstrip("/") + path

    async def rerank(self, query: str, texts: list[str], *, timeout_s: float | None = None) -> list[float]:
        """One relevance score per text, in the order given (higher is more relevant)."""
        if not texts:
            return []
        if len(texts) > MAX_TEXTS:
            raise RuntimeFailure(ErrorCode.invalid_input, f"at most {MAX_TEXTS} passages can be reranked at once", retryable=False)
        body = {"query": query, "texts": [t[: self.max_passage_chars] for t in texts], "truncate": True}
        timeout = min(self.timeout_s, timeout_s) if timeout_s is not None else self.timeout_s
        return _scores(await self._send("/rerank", body, timeout), len(texts))

    async def info(self, *, timeout_s: float = 10.0) -> dict[str, Any]:
        """TEI's `GET /info` (model id and type): a free call for the deploy probe. Sends no passage."""
        resp = await self._send("/info", None, timeout_s)
        try:
            data = resp.json()
        except ValueError:
            raise RuntimeFailure(ErrorCode.internal, "the reranker /info reply is not JSON") from None
        if not isinstance(data, dict):
            raise RuntimeFailure(ErrorCode.internal, "the reranker /info reply is not an object")
        model_type = data.get("model_type")
        return {"modelId": data.get("model_id"), "reranker": isinstance(model_type, dict) and "reranker" in model_type}

    async def _send(self, path: str, body: dict[str, Any] | None, timeout: float) -> httpx.Response:
        url = self._url(path)
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        transport = self._transport or guarded_transport(
            url, allow_private=self._allow_private, allowed_ports=self._ports, resolver=self._resolver
        )
        try:
            async with httpx.AsyncClient(transport=transport, timeout=max(timeout, 0.1), follow_redirects=False) as client:
                resp = await (client.get(url, headers=headers) if body is None else client.post(url, json=body, headers=headers))
        except httpx.TimeoutException as exc:
            raise RuntimeFailure(ErrorCode.timeout, "the reranker did not answer in time", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise RuntimeFailure(ErrorCode.unavailable, "the reranker cannot be reached", retryable=True) from exc
        status = resp.status_code
        if 300 <= status < 400:
            raise RuntimeFailure(ErrorCode.invalid_input, "the reranker answered with a redirect (not followed)", retryable=False)
        if status >= 500 or status == 429:
            code = ErrorCode.rate_limited if status == 429 else ErrorCode.unavailable
            raise RuntimeFailure(code, f"the reranker failed (HTTP {status})", retryable=True, provider_status=status)
        if status >= 400:
            detail = sanitize_provider_message(resp.text[:500], (self._token,) if self._token else ())
            raise RuntimeFailure(
                ErrorCode.invalid_input, f"the reranker rejected the request (HTTP {status})" + (f": {detail}" if detail else "")
            )
        if len(resp.content) > MAX_REPLY_BYTES:
            raise RuntimeFailure(ErrorCode.internal, "the reranker reply is too large")
        return resp


def _scores(resp: httpx.Response, n: int) -> list[float]:
    try:
        data: Any = resp.json()
    except ValueError:
        raise RuntimeFailure(ErrorCode.internal, "the reranker reply is not JSON") from None
    if not isinstance(data, list):
        raise RuntimeFailure(ErrorCode.internal, "the reranker reply is not a list")
    scores: list[float | None] = [None] * n
    for item in data:
        if not isinstance(item, dict):
            raise RuntimeFailure(ErrorCode.internal, "the reranker reply has an invalid item")
        index, score = item.get("index"), item.get("score")
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < n or not isinstance(score, int | float):
            raise RuntimeFailure(ErrorCode.internal, "the reranker reply has an invalid index or score")
        scores[index] = float(score)
    if any(s is None for s in scores):
        raise RuntimeFailure(ErrorCode.internal, "the reranker did not score every passage")
    return [float(s) for s in scores if s is not None]
