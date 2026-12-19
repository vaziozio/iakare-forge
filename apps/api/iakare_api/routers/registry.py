from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from iakare_api.auth import TenantRead
from iakare_api.deps import get_registry
from iakare_api.errors import ProblemError
from iakare_api.idempotency import IdempotentRoute
from iakare_api.schemas import InstantiateRequest
from iakare_core.registry.loader import Registry, RegistryError

router = APIRouter(prefix="/api/v1/registry", tags=["registry"], route_class=IdempotentRoute)
RegistryDep = Annotated[Registry, Depends(get_registry)]


@router.get("")
def registry_info(auth: TenantRead, registry: RegistryDep) -> dict[str, Any]:
    return {"version": registry.version, "statusCounts": registry.summary(), "templates": len(registry.templates())}


@router.get("/components")
def list_components(auth: TenantRead, registry: RegistryDep) -> list[dict[str, Any]]:
    return [m.model_dump(mode="json") for m in registry.components()]


@router.get("/components/{component_id}/{version}")
def get_component(auth: TenantRead, component_id: str, version: str, registry: RegistryDep) -> dict[str, Any]:
    m = registry.get_version(component_id, version)
    if m is None:
        raise ProblemError(404, "Component not found")
    return m.model_dump(mode="json")


@router.get("/templates")
def list_templates(auth: TenantRead, registry: RegistryDep) -> list[dict[str, Any]]:
    return [t.model_dump(mode="json") for t in registry.templates()]


@router.post("/templates/{template_id}/{version}/instantiate")
def instantiate(auth: TenantRead, template_id: str, version: str, body: InstantiateRequest, registry: RegistryDep) -> dict[str, Any]:
    try:
        inst = registry.instantiate_template(f"{template_id}@{version}", body.instanceId, body.parameters)
    except RegistryError as exc:
        raise ProblemError(404 if "unknown template" in str(exc) else 422, "Cannot instantiate template", str(exc)) from exc
    return inst.model_dump(mode="json")
