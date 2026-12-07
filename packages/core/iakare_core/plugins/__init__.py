"""Plugin SDK contracts (spec 04). No adapter implements them yet; see ADR-0005."""

from iakare_core.plugins.contracts import (
    AdapterError,
    AdapterResult,
    Budget,
    CapabilitySupport,
    ErrorCode,
    ExecutionContext,
    ModelAdapter,
    ProbeResult,
)

__all__ = [
    "AdapterError",
    "AdapterResult",
    "Budget",
    "CapabilitySupport",
    "ErrorCode",
    "ExecutionContext",
    "ModelAdapter",
    "ProbeResult",
]
