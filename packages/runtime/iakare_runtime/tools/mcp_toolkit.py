"""MCP toolkit over Streamable HTTP with the official SDK (mcp 2.3.0, MIT; spec 10, ADR-0012).

Order of checks for every call (spec 10): allowlist → effect → pinned schema → argument schema → budget, all before
any network traffic; then a bounded call, a sanitized and size-limited result, and a span. Server annotations are
never trusted to *allow* anything: a tool runs only when the operator allowed it by name AND the server declares it
read-only. Anything else (write, destructive or undeclared) is treated as a write: it is denied unless the operator
also listed it in `confirmTools`, and then it never runs when the model asks for it, only after the user confirms
the exact call (ADR-0017; the executor keeps the pending action).

`boundArguments` fills arguments from the platform instead of the model (session values given by the channel, the
pending action's id as an idempotency key, the agent's time zone). Bound arguments are removed from the schema the
model sees, and anything the model sends under those names is discarded.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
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
from iakare_runtime.tls import client_tls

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


def bound_arguments(config: dict[str, Any]) -> dict[str, str]:
    return {str(k): str(v) for k, v in (config.get("boundArguments") or {}).items()}


def model_schema(schema: dict[str, Any], bound: set[str]) -> dict[str, Any]:
    """The input schema without the arguments the platform fills in."""
    if not bound:
        return schema
    props = {k: v for k, v in (schema.get("properties") or {}).items() if k not in bound}
    out = dict(schema) | {"properties": props}
    if "required" in schema:
        out["required"] = [r for r in schema["required"] if r not in bound]
    return out


def _describe_for_model(tool: DiscoveredTool) -> str:
    if tool.effect == "read":
        return tool.description
    return (tool.description + " Calling it does not run it: it proposes the action, and it runs only after the user confirms.").strip()


def select(tools: list[DiscoveredTool], config: dict[str, Any]) -> Selection:
    allowed = set(config.get("allowedTools") or [])
    confirm = set(config.get("confirmTools") or [])
    denied = set(config.get("deniedTools") or [])
    pinned: dict[str, str] = dict(config.get("toolSchemaHashes") or {})
    sel = Selection()
    for t in tools:
        why = None
        if t.name in denied:
            why = "denied by configuration"
        elif t.name not in allowed:
            why = "not in the allowlist"
        elif t.effect != "read" and t.name not in confirm:
            why = f"effect is {t.effect}: a write runs only after the user confirms it; add it to confirmTools to allow that"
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

    def __init__(
        self,
        qid: str,
        target: str | MCPServer,
        config: dict[str, Any],
        *,
        bearer: str | None = None,
        connect: Callable[[], httpx2.AsyncBaseTransport] | None = None,  # connects to a checked address only (ADR-0058)
    ) -> None:
        self.qid = qid
        self._target = target
        self._config = config
        self._bearer = bearer
        self._connect = connect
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
                        transport=self._connect() if self._connect else None,
                        verify=client_tls(),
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
        """Discover, apply the policy and return what the model may call (bound arguments removed)."""
        self.selection = select(await self.discover(), self._config)
        bound = set(bound_arguments(self._config))
        return [ToolDef(t.name, _describe_for_model(t), model_schema(t.input_schema, bound)) for t in self.selection.offered.values()]

    def offers(self, name: str) -> bool:
        return name in self.selection.offered

    def needs_confirmation(self, name: str) -> bool:
        tool = self.selection.offered.get(name)
        return tool is not None and tool.effect != "read"

    def schema_hash(self, name: str) -> str | None:
        tool = self.selection.offered.get(name)
        return tool.schema_hash if tool else None

    def bind(self, name: str, values: dict[str, str | None]) -> dict[str, Any] | str:
        """Arguments of `name` filled by the platform, from `values` (keys such as `session.customer_phone`,
        `action.id`, `agent.timezone`); a reason when one of them has no value."""
        tool = self.selection.offered.get(name)
        if tool is None:
            return {}
        out: dict[str, Any] = {}
        for arg, source in bound_arguments(self._config).items():
            if arg not in (tool.input_schema.get("properties") or {}):
                continue
            value = values.get(source)
            if value in (None, ""):
                what = "the session has no value" if source.startswith("session.") else "no value is available"
                return f"argument '{arg}' is bound to {source}, but {what}"
            out[arg] = value
        return out

    def knows(self, name: str) -> bool:
        """Discovered here, offered or not (a refusal then carries this toolkit's reason)."""
        return name in self.selection.offered or any(e["tool"] == name for e in self.selection.excluded)

    def arguments(self, call: ToolCall, bound: dict[str, Any]) -> dict[str, Any] | None:
        """The model's arguments without the bound names, then the bound values (the platform's always win)."""
        if call.arguments is None:
            return None
        names = set(bound_arguments(self._config))
        return {k: v for k, v in call.arguments.items() if k not in names} | bound

    def check(self, call: ToolCall, bound: dict[str, Any] | None = None) -> str | None:
        """Every reason to refuse a call before the network; None when the call may run."""
        tool = self.selection.offered.get(call.name)
        if tool is None:
            known = next((e["reason"] for e in self.selection.excluded if e["tool"] == call.name), None)
            return f"tool is not offered ({known})" if known else "unknown tool"
        args = self.arguments(call, bound or {})
        if args is None:
            return "arguments are not valid JSON"
        try:
            jsonschema.validate(args, tool.input_schema)
        except jsonschema.ValidationError as exc:
            return f"arguments do not match the tool schema: {_clean(exc.message, 200)}"
        except jsonschema.SchemaError:
            return "the tool's input schema is invalid"
        if self._max_calls is not None and self._calls >= int(self._max_calls):
            return "call budget of this toolkit is exhausted"
        return None

    async def call(self, call: ToolCall, bound: dict[str, Any] | None = None, *, confirmed: bool = False) -> ToolOutcome:
        """Run one call. A write runs only with confirmed=True, which only the executor sets, for an action the user
        confirmed; asked for directly by the model it is refused here as well (defence in depth)."""
        if (reason := self.check(call, bound)) is not None:
            return ToolOutcome("blocked", f"Tool call refused: {reason}.", reason)
        if self.needs_confirmation(call.name) and not confirmed:
            return ToolOutcome("blocked", "Tool call refused: it needs the user's confirmation.", "needs confirmation")
        client = self._require()
        self._calls += 1
        started = time.perf_counter()
        try:
            result = await client.call_tool(call.name, self.arguments(call, bound or {}), read_timeout_seconds=self._timeout_s)
        except MCPError as exc:
            ms = _ms(started)
            if exc.code == REQUEST_TIMEOUT:
                # Never replayed automatically: for a write the outcome is unknown; its idempotency key makes a retry safe.
                return ToolOutcome("timeout", "Tool call timed out; the result is unknown.", "timeout", ms)
            return ToolOutcome("error", f"Tool call failed (MCP error {exc.code}).", f"mcp error {exc.code}", ms)
        except Exception:  # noqa: BLE001 - transport failure of one call becomes an observable tool error
            return ToolOutcome("error", "Tool call failed: the server is unreachable.", "unreachable", _ms(started))
        text, size, truncated = self._render(result)
        status: CallStatus = "error" if result.is_error else "ok"
        return ToolOutcome(status, text, "tool reported an error" if result.is_error else None, _ms(started), size, truncated)

    async def reset(self, tool: str, now: str | None) -> ToolOutcome:
        """Evaluation only (ADR-0018): call a sandbox's reset tool before a case. It is never offered to the model and
        the caller only uses it on a toolkit the evaluation declared as a sandbox. `now` is sent when its schema has it."""
        found = next((t for t in await self.discover() if t.name == tool), None)
        if found is None:
            return ToolOutcome("blocked", f"Reset refused: the server has no tool {tool}.", "reset tool not found")
        args = {"now": now} if now and "now" in (found.input_schema.get("properties") or {}) else {}
        started = time.perf_counter()
        try:
            result = await self._require().call_tool(tool, args, read_timeout_seconds=self._timeout_s)
        except MCPError as exc:
            return ToolOutcome("error", f"Reset failed (MCP error {exc.code}).", f"mcp error {exc.code}", _ms(started))
        except Exception:  # noqa: BLE001 - transport failure becomes an observable error
            return ToolOutcome("error", "Reset failed: the server is unreachable.", "unreachable", _ms(started))
        text, size, truncated = self._render(result)
        if result.is_error:
            return ToolOutcome("error", text, "reset tool reported an error", _ms(started), size, truncated)
        return ToolOutcome("ok", text, None, _ms(started), size, truncated)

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
