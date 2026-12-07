"""MCP toolkit over Streamable HTTP with the official SDK (mcp 2.3.0, MIT; spec 10, ADR-0012).

Order of checks for every call (spec 10): allowlist → effect → pinned schema → argument schema → budget, all before
any network traffic; then a bounded call, a sanitized and size-limited result, and a span. Server annotations are
never trusted to *allow* anything: a tool runs only when the operator allowed it by name AND the server declares it
read-only. Anything else (write, destructive or undeclared) is treated as a write and denied, because human approval
of writes is not implemented yet.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx2
import jsonschema
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from mcp_types import REQUEST_TIMEOUT, CallToolResult, TextContent, Tool

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.providers.base import ToolCall, ToolDef

log = logging.getLogger("iakare.tools")

Effect = Literal["read", "write", "unknown"]
CallStatus = Literal["ok", "blocked", "error", "timeout"]

DEFAULT_TIMEOUT_MS = 10_000
DEFAULT_MAX_OUTPUT_BYTES = 16_384
MAX_LIST_PAGES = 10
MAX_TOOLS = 128
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # accepted by every provider we call (OpenAI 64, Anthropic 128)


@dataclass(frozen=True)
class DiscoveredTool:
    name: str
    title: str | None
    description: str
    input_schema: dict[str, Any]
    effect: Effect
    schema_hash: str
    read_only_hint: bool | None
    destructive_hint: bool | None


@dataclass(frozen=True)
class ToolOutcome:
    status: CallStatus
    content: str  # what the model sees (data); for blocked/error a short sanitized reason
    reason: str | None = None
    duration_ms: float = 0.0
    output_bytes: int = 0
    truncated: bool = False


def effect_of(tool: Tool) -> Effect:
    ann = tool.annotations
    if ann is None or ann.read_only_hint is None:
        return "unknown"
    if ann.read_only_hint is True and ann.destructive_hint is not True:
        return "read"
    return "write"


def schema_hash(tool: Tool) -> str:
    """Identity of what the operator approved: name, input/output schema and declared effect."""
    body = {"name": tool.name, "input": tool.input_schema, "output": tool.output_schema, "effect": effect_of(tool)}
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def describe(tool: Tool) -> DiscoveredTool:
    ann = tool.annotations
    return DiscoveredTool(
        name=tool.name,
        title=tool.title or (ann.title if ann else None),
        description=_clean(tool.description or "", 1000),
        input_schema=dict(tool.input_schema or {"type": "object"}),
        effect=effect_of(tool),
        schema_hash=schema_hash(tool),
        read_only_hint=ann.read_only_hint if ann else None,
        destructive_hint=ann.destructive_hint if ann else None,
    )


def _clean(text: str, limit: int) -> str:
    return _CONTROL.sub("", text)[:limit]


@dataclass
class Selection:
    """Which discovered tools this toolkit offers to the model, and why the others are not offered."""

    offered: dict[str, DiscoveredTool] = field(default_factory=dict)
    excluded: list[dict[str, str]] = field(default_factory=list)


def select(tools: list[DiscoveredTool], config: dict[str, Any]) -> Selection:
    allowed = set(config.get("allowedTools") or [])
    denied = set(config.get("deniedTools") or [])
    pinned: dict[str, str] = dict(config.get("toolSchemaHashes") or {})
    sel = Selection()
    for t in tools:
        why = None
        if t.name in denied:
            why = "denied by configuration"
        elif t.name not in allowed:
            why = "not in the allowlist"
        elif t.effect != "read":
            why = f"effect is {t.effect}: writes need human approval, which is not supported yet"
        elif t.name in pinned and pinned[t.name] != t.schema_hash:
            why = "schema changed since it was approved: review and allow it again"
        elif not _NAME.match(t.name):
            why = "tool name is not accepted by model providers"
        if why:
            sel.excluded.append({"tool": t.name, "reason": why})
        else:
            sel.offered[t.name] = t
    for name in sorted(allowed - {t.name for t in tools}):
        sel.excluded.append({"tool": name, "reason": "allowed but not offered by the server"})
    return sel


class McpToolkit:
    """One connection per invocation. `target` is a URL (Streamable HTTP) or, in tests, an in-process MCPServer."""

    def __init__(self, qid: str, target: str | MCPServer, config: dict[str, Any], *, bearer: str | None = None) -> None:
        self.qid = qid
        self._target = target
        self._config = config
        self._bearer = bearer
        self._timeout_s = int(config.get("timeoutMs") or DEFAULT_TIMEOUT_MS) / 1000
        self._max_bytes = int(config.get("maxOutputBytes") or DEFAULT_MAX_OUTPUT_BYTES)
        self._max_calls = config.get("maxCalls")
        self._calls = 0
        self._stack: AsyncExitStack | None = None
        self._client: Client | None = None
        self._auth_status: int | None = None  # the SDK reports a 401/403 only as a generic error: watch it here
        self.selection = Selection()

    def __repr__(self) -> str:
        return f"McpToolkit({self.qid!r}, <credential redacted>)"

    async def __aenter__(self) -> McpToolkit:
        stack = AsyncExitStack()
        try:
            if isinstance(self._target, str):
                headers = {"Authorization": f"Bearer {self._bearer}"} if self._bearer else {}
                http = await stack.enter_async_context(
                    httpx2.AsyncClient(
                        headers=headers,
                        timeout=httpx2.Timeout(self._timeout_s),
                        follow_redirects=False,
                        event_hooks={"response": [self._watch]},
                    )
                )
                server: Any = streamable_http_client(self._target, http_client=http)
            else:
                server = self._target
            # No sampling, elicitation or roots callbacks: the server cannot ask this client for anything.
            self._client = await stack.enter_async_context(Client(server, read_timeout_seconds=self._timeout_s, cache=None))
        except Exception as exc:  # noqa: BLE001 - SDK transport errors vary (groups, httpx2, MCPError); all map to a typed failure
            await stack.aclose()
            raise self._failure(exc) from None
        self._stack = stack
        return self

    async def _watch(self, response: httpx2.Response) -> None:
        if response.status_code in (401, 403):
            self._auth_status = response.status_code

    def _failure(self, exc: BaseException) -> RuntimeFailure:
        if self._auth_status is not None:
            return RuntimeFailure(ErrorCode.unauthenticated, f"{self.qid}: MCP server rejected the credential ({self._auth_status})")
        return _connect_failure(self.qid, exc)

    async def __aexit__(self, *exc: object) -> None:
        if self._stack is not None:
            stack, self._stack, self._client = self._stack, None, None
            try:
                await stack.aclose()
            except Exception as err:  # noqa: BLE001 - closing a broken session must not hide the run's own result
                log.info("toolkit %s: session close failed (%s)", self.qid, type(err).__name__)

    async def discover(self) -> list[DiscoveredTool]:
        client = self._require()
        tools: list[DiscoveredTool] = []
        cursor: str | None = None
        try:
            for _ in range(MAX_LIST_PAGES):
                page = await client.list_tools(cursor=cursor)
                tools.extend(describe(t) for t in page.tools)
                cursor = page.next_cursor
                if not cursor or len(tools) >= MAX_TOOLS:
                    break
        except MCPError as exc:
            if self._auth_status is not None:
                raise self._failure(exc) from None
            raise RuntimeFailure(ErrorCode.unavailable, f"{self.qid}: tool discovery failed (MCP error {exc.code})") from None
        except Exception as exc:  # noqa: BLE001 - see __aenter__
            raise self._failure(exc) from None
        return tools[:MAX_TOOLS]

    async def tools(self) -> list[ToolDef]:
        """Discover, apply the policy and return what the model may call."""
        self.selection = select(await self.discover(), self._config)
        return [ToolDef(t.name, t.description, t.input_schema) for t in self.selection.offered.values()]

    def offers(self, name: str) -> bool:
        return name in self.selection.offered

    def knows(self, name: str) -> bool:
        """Discovered here, offered or not (a refusal then carries this toolkit's reason)."""
        return name in self.selection.offered or any(e["tool"] == name for e in self.selection.excluded)

    def check(self, call: ToolCall) -> str | None:
        """Every reason to refuse a call before the network; None when the call may run."""
        tool = self.selection.offered.get(call.name)
        if tool is None:
            known = next((e["reason"] for e in self.selection.excluded if e["tool"] == call.name), None)
            return f"tool is not offered ({known})" if known else "unknown tool"
        if call.arguments is None:
            return "arguments are not valid JSON"
        try:
            jsonschema.validate(call.arguments, tool.input_schema)
        except jsonschema.ValidationError as exc:
            return f"arguments do not match the tool schema: {_clean(exc.message, 200)}"
        except jsonschema.SchemaError:
            return "the tool's input schema is invalid"
        if self._max_calls is not None and self._calls >= int(self._max_calls):
            return "call budget of this toolkit is exhausted"
        return None

    async def call(self, call: ToolCall) -> ToolOutcome:
        if (reason := self.check(call)) is not None:
            return ToolOutcome("blocked", f"Tool call refused: {reason}.", reason)
        client = self._require()
        self._calls += 1
        started = time.perf_counter()
        try:
            result = await client.call_tool(call.name, call.arguments, read_timeout_seconds=self._timeout_s)
        except MCPError as exc:
            ms = _ms(started)
            if exc.code == REQUEST_TIMEOUT:
                # Read-only by policy, so an unknown outcome is harmless; it is still never replayed automatically.
                return ToolOutcome("timeout", "Tool call timed out; the result is unknown.", "timeout", ms)
            return ToolOutcome("error", f"Tool call failed (MCP error {exc.code}).", f"mcp error {exc.code}", ms)
        except Exception:  # noqa: BLE001 - transport failure of one call becomes an observable tool error
            return ToolOutcome("error", "Tool call failed: the server is unreachable.", "unreachable", _ms(started))
        text, size, truncated = self._render(result)
        status: CallStatus = "error" if result.is_error else "ok"
        return ToolOutcome(status, text, "tool reported an error" if result.is_error else None, _ms(started), size, truncated)

    def _render(self, result: CallToolResult) -> tuple[str, int, bool]:
        """Tool output is untrusted data: text blocks and structured content only, control characters removed,
        cut at maxOutputBytes. Images, audio and embedded resources are not passed to the model."""
        pieces: list[str] = []
        if result.structured_content is not None:
            pieces.append(json.dumps(result.structured_content, ensure_ascii=False, sort_keys=True))
        else:
            pieces.extend(b.text for b in result.content if isinstance(b, TextContent))
            skipped = sum(1 for b in result.content if not isinstance(b, TextContent))
            if skipped:
                pieces.append(f"[{skipped} non-text content block(s) omitted]")
        raw = _CONTROL.sub("", "\n".join(pieces)).encode("utf-8")
        if len(raw) <= self._max_bytes:
            return raw.decode("utf-8"), len(raw), False
        cut = raw[: self._max_bytes].decode("utf-8", errors="ignore")
        return cut + "\n[output truncated]", len(raw), True

    def _require(self) -> Client:
        if self._client is None:
            raise RuntimeFailure(ErrorCode.internal, f"{self.qid}: toolkit is not connected")
        return self._client


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _connect_failure(qid: str, exc: BaseException) -> RuntimeFailure:
    if isinstance(exc, RuntimeFailure):
        return exc
    if isinstance(exc, MCPError):
        return RuntimeFailure(ErrorCode.unavailable, f"{qid}: MCP server refused the session (error {exc.code})")
    if isinstance(exc, (TimeoutError, httpx2.TimeoutException)):
        return RuntimeFailure(ErrorCode.timeout, f"{qid}: MCP server did not answer in time")
    status = _http_status(exc)
    if status in (401, 403):
        return RuntimeFailure(ErrorCode.unauthenticated, f"{qid}: MCP server rejected the credential ({status})")
    return RuntimeFailure(ErrorCode.unavailable, f"{qid}: MCP server is unreachable")


def _http_status(exc: BaseException) -> int | None:
    """The SDK may wrap transport errors in exception groups; look for an HTTP status anywhere inside."""
    if isinstance(exc, httpx2.HTTPStatusError):
        return exc.response.status_code
    for inner in getattr(exc, "exceptions", ()) or ():
        if (found := _http_status(inner)) is not None:
            return found
    cause = exc.__cause__ or exc.__context__
    return _http_status(cause) if cause is not None and cause is not exc else None
