from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from evalmesh_core.plugins.contracts import (
    AdapterError,
    AdapterResult,
    Connection,
    ErrorCode,
    ExecutionContext,
    ModelAdapter,
    ProbeResult,
)


def test_execution_context_is_immutable():
    ctx = ExecutionContext(tenant_id="t", project_id="p", run_id="r", actor="a", deadline=datetime.now(UTC) + timedelta(seconds=30))
    with pytest.raises(ValidationError):
        ctx.tenant_id = "other"  # type: ignore[misc]


def test_typed_result_and_error():
    err = AdapterError(code=ErrorCode.rate_limited, message="slow down", retryable=True)
    res: AdapterResult[list[str]] = AdapterResult(ok=False, error=err)
    assert res.error is not None and res.error.retryable
    ok = AdapterResult[list[str]](ok=True, value=["m1"])
    assert ok.value == ["m1"]
    with pytest.raises(ValidationError):
        AdapterResult[list[str]](ok=True, value=[1, {}])


def test_protocol_runtime_check():
    class Fake:
        async def probe(self, connection, ctx):
            return ProbeResult(stage="ok", ok=True)

        async def discover_models(self, connection, ctx): ...

        async def infer(self, connection, request, ctx): ...

    assert isinstance(Fake(), ModelAdapter)
    assert not isinstance(object(), ModelAdapter)
    Connection(id="c", component_ref="model.gemini@0.1.0", config={}, credential_refs={"api": "secret://x"})
