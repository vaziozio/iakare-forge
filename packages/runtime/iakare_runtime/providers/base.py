from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

Purpose = Literal["generate", "embed", "unknown"]


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class ChatRequest:
    model: str
    system: str
    messages: list[ChatMessage]
    max_output_tokens: int | None = None
    temperature: float | None = None
    timeout_s: float = 30.0
    reasoning_effort: str | None = None  # OpenAI-compatible only; None = not sent


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int | None = None  # as reported by the provider; None when not reported
    output_tokens: int | None = None
    provider_request_id: str | None = None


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
