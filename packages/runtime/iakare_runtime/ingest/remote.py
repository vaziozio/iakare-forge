"""Parser services over HTTP (`parser.http`, ADR-0033).

The uploaded bytes go to ``POST {baseUrl}/parse`` unchanged, with the detected MIME type and the file name; the
service answers with pages. The endpoint passes the SSRF guard before every request, redirects are never followed
and the reply is read up to a byte limit. Nothing here logs or raises with document content.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from itertools import pairwise
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, sanitize_provider_message
from iakare_runtime.ingest.parse import Page, Parsed, normalize
from iakare_runtime.netguard import DEFAULT_ALLOWED_PORTS, Resolver, check_endpoint, system_resolver
from iakare_runtime.pinning import guarded_transport

CONTRACT = "parse@1"
DEFAULT_TIMEOUT_MS = 30_000
DEFAULT_MAX_PAGES = 500
DEFAULT_MAX_CHARS = 2_000_000
_PARSER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@:-]{0,29}$")


class _ReplyPage(BaseModel):
    model_config = ConfigDict(extra="ignore")
    number: int = Field(ge=1)
    text: str


class _Reply(BaseModel):
    model_config = ConfigDict(extra="ignore")
    parser: str
    pages: list[_ReplyPage]
    warning: str | None = None


@dataclass(frozen=True)
class RemoteParsed:
    parsed: Parsed
    parser: str  # the service's own name@version, as it reported it
    duration_ms: int


class HttpParser:
    """One configured parser service. ``transport`` is for tests (an in-process ASGI app); production uses the
    network after the SSRF guard."""

    def __init__(
        self,
        base_url: str,
        *,
        mime_types: frozenset[str],
        token: str | None = None,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        max_pages: int = DEFAULT_MAX_PAGES,
        max_chars: int = DEFAULT_MAX_CHARS,
        allow_private_endpoints: bool = False,
        allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url
        self.mime_types = mime_types
        self._token = token
        self.timeout_s = timeout_ms / 1000
        self.max_pages = max_pages
        self.max_chars = max_chars
        self._allow_private = allow_private_endpoints
        self._ports = allowed_ports
        self._resolver = resolver
        self._transport = transport
        # JSON escapes can double the size of the text; the envelope adds little.
        self.max_reply_bytes = max_chars * 2 + 64 * 1024

    def _url(self) -> str:
        # Checked again before every request (a clear error early); the transport connects only to a checked address.
        base = check_endpoint(self.base_url, allow_private=self._allow_private, allowed_ports=self._ports, resolver=self._resolver)
        return base + "/parse"

    async def parse(self, data: bytes, mime: str, filename: str) -> RemoteParsed:
        if mime not in self.mime_types:
            raise RuntimeFailure(ErrorCode.unsupported, f"the parser service does not handle {mime}", retryable=False)
        url = self._url()
        headers = {"Content-Type": mime, "X-Iakare-Filename": quote(filename, safe=""), "Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        transport = self._transport or guarded_transport(
            url, allow_private=self._allow_private, allowed_ports=self._ports, resolver=self._resolver
        )
        started = time.monotonic()
        try:
            async with (
                httpx.AsyncClient(transport=transport, timeout=self.timeout_s, follow_redirects=False) as client,
                client.stream("POST", url, content=data, headers=headers) as response,
            ):
                body = await self._read(response)
                status = response.status_code
        except httpx.TimeoutException as exc:
            raise RuntimeFailure(ErrorCode.timeout, "the parser service did not answer in time", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise RuntimeFailure(ErrorCode.unavailable, "the parser service cannot be reached", retryable=True) from exc
        duration_ms = int((time.monotonic() - started) * 1000)
        if 300 <= status < 400:
            raise RuntimeFailure(ErrorCode.invalid_input, "the parser service answered with a redirect (not followed)", retryable=False)
        if status >= 500 or status == 429:
            code = ErrorCode.rate_limited if status == 429 else ErrorCode.unavailable
            raise RuntimeFailure(code, f"the parser service failed (HTTP {status})", retryable=True, provider_status=status)
        if status >= 400:
            detail = sanitize_provider_message(_detail(body), (self._token,) if self._token else ())
            message = f"the parser service rejected the document (HTTP {status})" + (f": {detail}" if detail else "")
            raise RuntimeFailure(ErrorCode.invalid_input, message, retryable=False, provider_status=status)
        reply = self._reply(body)
        if not _PARSER_NAME.match(reply.parser):
            raise RuntimeFailure(ErrorCode.invalid_input, "the parser service reported an invalid parser name", retryable=False)
        return RemoteParsed(self._parsed(reply), reply.parser, duration_ms)

    async def _read(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        size = 0
        async for part in response.aiter_bytes():
            size += len(part)
            if size > self.max_reply_bytes:
                raise RuntimeFailure(ErrorCode.invalid_input, "the parser service reply is too large", retryable=False)
            chunks.append(part)
        return b"".join(chunks)

    def _reply(self, body: bytes) -> _Reply:
        try:
            return _Reply.model_validate_json(body)
        except ValidationError as exc:
            raise RuntimeFailure(
                ErrorCode.invalid_input, "the parser service reply breaks the contract (parse@1)", retryable=False
            ) from exc

    def _parsed(self, reply: _Reply) -> Parsed:
        if len(reply.pages) > self.max_pages:
            raise RuntimeFailure(ErrorCode.invalid_input, f"the parser service returned more than {self.max_pages} pages", retryable=False)
        numbers = [p.number for p in reply.pages]
        if any(b <= a for a, b in pairwise(numbers)):
            raise RuntimeFailure(ErrorCode.invalid_input, "page numbers from the parser service must increase", retryable=False)
        pages = [Page(p.number, text) for p in reply.pages if (text := normalize(p.text))]
        if not pages:
            raise RuntimeFailure(ErrorCode.unsupported, "the parser service returned no text", retryable=False)
        if sum(len(p.text) for p in pages) > self.max_chars:
            raise RuntimeFailure(
                ErrorCode.invalid_input, f"the parser service returned more than {self.max_chars} characters", retryable=False
            )
        warning = sanitize_provider_message(reply.warning) if reply.warning else None
        return Parsed(pages, max(numbers) if numbers else len(pages), warning)


def _detail(body: bytes) -> str | None:
    try:
        data: Any = json.loads(body)
    except ValueError:
        return None
    detail = data.get("detail") if isinstance(data, dict) else None
    return detail if isinstance(detail, str) else None


def parser_settings(config: dict[str, Any]) -> dict[str, Any]:
    """The node's configuration with the manifest's defaults (ADR-0033)."""
    return {
        "mime_types": frozenset(config.get("mimeTypes") or ()),
        "timeout_ms": int(config.get("timeoutMs") or DEFAULT_TIMEOUT_MS),
        "max_pages": int(config.get("maxPages") or DEFAULT_MAX_PAGES),
        "max_chars": int(config.get("maxChars") or DEFAULT_MAX_CHARS),
    }
