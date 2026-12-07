from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_settings_dep
from iakare_core.ir.models import StackSpec
from iakare_core.planner.wizard import ExecutionSummary, LocalEndpoint, Recommendation, ToolServer, WizardInput, recommend
from iakare_core.registry.loader import Registry
from iakare_runtime.executor import NotRunnable, compile_ingestion, compile_serving

router = APIRouter(prefix="/api/v1/wizard", tags=["wizard"])
RegistryDep = Annotated[Registry, Depends(get_registry)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def execution_summary(stack: StackSpec, registry: Registry) -> ExecutionSummary:
    """Ask the real runtime compiler whether this design could run in this version (no call is made)."""
    reasons: list[str] = []
    try:
        compile_serving(stack, registry)
    except NotRunnable as exc:
        reasons += [r["reason"] for r in exc.reasons]
    try:
        compile_ingestion(stack, registry)
    except NotRunnable as exc:
        reasons += [r["reason"] for r in exc.reasons if "no ingestion pipeline" not in r["reason"]]
    unique = list(dict.fromkeys(reasons))
    needs = [r for r in unique if r.endswith("is not set") or "allow at least one tool" in r]
    blockers = [r for r in unique if r not in needs]
    return ExecutionSummary(canRun=not blockers, needsConfig=needs, blockers=blockers)


@router.post("/recommendations")
def recommendations(body: WizardInput, registry: RegistryDep, settings: SettingsDep) -> Recommendation:
    """Return validated candidate architectures for the answers. Deterministic, no LLM, nothing persisted."""
    local = (
        LocalEndpoint(
            baseUrl=settings.local_model_url,
            chatModel=settings.local_chat_model,
            embedModel=settings.local_embed_model,
            embedMaxTokens=settings.local_embed_max_tokens,
        )
        if settings.local_model_url
        else None
    )
    tool_server = (
        ToolServer(baseUrl=settings.demo_mcp_url, readTools=["get_order_status"], description="demo server, fictional order data")
        if settings.demo_mcp_url
        else None
    )
    rec = recommend(body, registry, local, tool_server)
    for c in rec.candidates:
        c.execution = execution_summary(StackSpec.model_validate(c.stack), registry)
    return rec
