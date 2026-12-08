from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

Purpose = Literal["generate", "embed", "unknown"]


@dataclass(frozen=True)
class ToolDef:
    """A tool offered to the model: name, description and JSON Schema of its arguments (from MCP discovery)."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    """A tool call requested by the model. Arguments are parsed JSON; `None` when the model sent invalid JSON."""

    id: str
    name: str
    arguments: dict[str, Any] | None


@dataclass(frozen=True)
class ChatMessage:
    """One turn. `assistant` turns may carry tool calls; `tool` turns carry the result of one call (as data).

    `raw` is the provider's own representation of an assistant turn, echoed back verbatim to the same provider
    (Gemini thought signatures, Anthropic content blocks). It never crosses providers and is never stored."""

    role: Literal["user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None
    is_error: bool = False
    raw: Any = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class ChatRequest:
    model: str
    system: str
    messages: list[ChatMessage]
    max_output_tokens: int | None = None
    temperature: float | None = None
    timeout_s: float = 30.0
    reasoning_effort: str | None = None  # OpenAI-compatible only; None = not sent
    tools: tuple[ToolDef, ...] = ()  # empty: no tools offered
    json_output: bool = False  # ask for a JSON object where the API has a JSON mode (OpenAI/compatible, Gemini)


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int | None = None  # as reported by the provider; None when not reported
    output_tokens: int | None = None
    provider_request_id: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    raw: Any = field(default=None, compare=False, repr=False)  # provider turn to echo back with tool results


@dataclass(frozen=True)
class ModelInfo:
    id: str
    display_name: str | None = None
    purposes: list[Purpose] = field(default_factory=list)


class Provider(Protocol):
    name: str

    async def generate(self, request: ChatRequest) -> Completion: ...

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]: ...

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]: ...


@runtime_checkable
class StreamingProvider(Protocol):
    """Optional capability: yields text deltas, then exactly one final Completion (full text and usage)."""

    def generate_stream(self, request: ChatRequest) -> AsyncIterator[str | Completion]: ...
