from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from evalmesh_api.deps import get_registry
from evalmesh_core.planner.wizard import Recommendation, WizardInput, recommend
from evalmesh_core.registry.loader import Registry

router = APIRouter(prefix="/api/v1/wizard", tags=["wizard"])
RegistryDep = Annotated[Registry, Depends(get_registry)]


@router.post("/recommendations")
def recommendations(body: WizardInput, registry: RegistryDep) -> Recommendation:
    """Return validated candidate architectures for the answers. Deterministic, no LLM, nothing persisted."""
    return recommend(body, registry)
