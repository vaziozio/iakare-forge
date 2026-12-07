"""Typed adapter contracts shared by every plugin (spec 04, 10, 11, 12, 14).

These are interfaces only. An adapter becomes executable only after it is registered in
``evalmesh_core.registry.loader.REGISTERED_ADAPTERS`` and its contract tests pass.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field


class ErrorCode(StrEnum):
    invalid_input = "invalid_input"
    unauthenticated = "unauthenticated"
    forbidden = "forbidden"
    not_found = "not_found"
    rate_limited = "rate_limited"
    unavailable = "unavailable"
    exhausted = "exhausted"  # budget / quota
    timeout = "timeout"
    unsupported = "unsupported"
    unknown_effect = "unknown_effect"  # ambiguous outcome of a side-effecting call
    internal = "internal"


class AdapterError(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: ErrorCode
    message: str = Field(description="Sanitized; never contains secrets or payloads.")
    retryable: bool = False
    provider_request_id: str | None = None


class CapabilitySupport(BaseModel):
    capability: str
    status: Literal["supported", "unsupported", "unknown"]
    source: Literal["probe", "manifest", "user_declared"]
    observed_at: datetime | None = None


class AdapterResult[T](BaseModel):
    ok: bool
    value: T | None = None
    error: AdapterError | None = None
    external_ids: dict[str, str] = Field(default_factory=dict)
    capabilities: list[CapabilitySupport] = Field(default_factory=list)


class ProbeResult(BaseModel):
    stage: Literal["authentication", "connectivity", "permission", "capability", "ok"]
    ok: bool
    latency_ms: float | None = None
    detail: str = ""
    capabilities: list[CapabilitySupport] = Field(default_factory=list)


class Budget(BaseModel):
    max_tokens: int | None = None
    max_cost_usd: float | None = None
    max_steps: int | None = None
    max_tool_calls: int | None = None


class ExecutionContext(BaseModel):
    """Passed to every adapter call: tenancy, identity, deadline, budget and trace correlation."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    project_id: str
    run_id: str
    actor: str
    trace_id: str | None = None
    deadline: datetime
    budget: Budget = Field(default_factory=Budget)
    cancelled: bool = False


class Connection(BaseModel):
    id: str
    component_ref: str
    config: dict[str, Any]
    credential_refs: dict[str, str]


@runtime_checkable
class ModelAdapter(Protocol):
    async def probe(self, connection: Connection, ctx: ExecutionContext) -> ProbeResult: ...
    async def discover_models(self, connection: Connection, ctx: ExecutionContext) -> AdapterResult[list[str]]: ...
    async def infer(self, connection: Connection, request: dict[str, Any], ctx: ExecutionContext) -> AdapterResult[dict[str, Any]]: ...


@runtime_checkable
class Embedder(Protocol):
    async def embed(self, connection: Connection, texts: Sequence[str], ctx: ExecutionContext) -> AdapterResult[list[list[float]]]: ...


@runtime_checkable
class VectorStore(Protocol):
    async def upsert(self, connection: Connection, points: Sequence[dict[str, Any]], ctx: ExecutionContext) -> AdapterResult[int]: ...
    async def query(
        self, connection: Connection, vector: Sequence[float], top_k: int, filters: dict[str, Any], ctx: ExecutionContext
    ) -> AdapterResult[list[dict[str, Any]]]: ...
    async def delete(self, connection: Connection, ids: Sequence[str], ctx: ExecutionContext) -> AdapterResult[int]: ...


@runtime_checkable
class ToolGateway(Protocol):
    async def discover(self, connection: Connection, ctx: ExecutionContext) -> AdapterResult[list[dict[str, Any]]]: ...
    async def invoke(
        self, connection: Connection, tool: str, arguments: dict[str, Any], ctx: ExecutionContext
    ) -> AdapterResult[dict[str, Any]]: ...


@runtime_checkable
class TraceAdapter(Protocol):
    async def probe(self, connection: Connection, ctx: ExecutionContext) -> ProbeResult: ...
    async def read(
        self, connection: Connection, cursor: str | None, filters: dict[str, Any], ctx: ExecutionContext
    ) -> AdapterResult[list[dict[str, Any]]]: ...
    async def write_score(self, connection: Connection, result: dict[str, Any], ctx: ExecutionContext) -> AdapterResult[str]: ...


@runtime_checkable
class Evaluator(Protocol):
    def describe(self) -> dict[str, Any]: ...
    async def evaluate(self, example: dict[str, Any], judge: Connection | None, ctx: ExecutionContext) -> AdapterResult[dict[str, Any]]: ...


@runtime_checkable
class Provisioner(Protocol):
    async def plan(self, spec: dict[str, Any], observed_state: dict[str, Any], ctx: ExecutionContext) -> AdapterResult[dict[str, Any]]: ...
    async def apply(self, approved_plan: dict[str, Any], ctx: ExecutionContext) -> AdapterResult[dict[str, Any]]: ...
    async def verify(self, operation_id: str, ctx: ExecutionContext) -> AdapterResult[dict[str, Any]]: ...
