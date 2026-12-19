"""Plan, approve, apply and verify a local release (ADR-0028). Approval names the plan hash exactly."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.auth import Deploy, StackRead
from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.idempotency import Idempotent, IdempotentRoute
from iakare_api.models import DeploymentOperation, DeploymentPlan
from iakare_api.runtime import deploy
from iakare_api.runtime.deps import RuntimeDeps, get_runtime
from iakare_api.services import audit, get_stack
from iakare_core.deploy import GateOverride
from iakare_core.registry.loader import Registry

router = APIRouter(prefix="/api/v1/stacks/{stack_id}", tags=["deployments"], route_class=IdempotentRoute)
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RegistryDep = Annotated[Registry, Depends(get_registry)]
RuntimeDep = Annotated[RuntimeDeps, Depends(get_runtime)]


class GateOverrideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=10, max_length=300)


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int | None = Field(default=None, ge=1)  # default: the latest saved version
    # ADR-0046: plan a release without passing quality evidence (a hotfix, a rollback). Project admins only.
    gateOverride: GateOverrideIn | None = None


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hash: str = Field(min_length=10, max_length=80)


@router.get("/release")
def get_release(auth: StackRead, stack_id: str, session: SessionDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    return {"release": deploy.release_out(deploy.release_of(session, stack)), "latestRevision": stack.latest_revision or None}


@router.post("/plans", status_code=status.HTTP_201_CREATED)
def create_plan(
    auth: Deploy, idem: Idempotent, stack_id: str, body: PlanIn, session: SessionDep, settings: SettingsDep, registry: RegistryDep
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    override = None
    if body.gateOverride is not None:
        if not auth.can("project:manage", stack.project_id):
            raise ProblemError(403, "Project admin required", "Only the project's admins may release without passing evidence.")
        override = GateOverride(by=auth.user_id, reason=body.gateOverride.reason)
    row = deploy.create_plan(session, stack, registry, settings, body.revision, auth.user_id, override)
    detail: dict[str, Any] = {"revision": row.revision, "hash": row.hash, "quality": row.body["quality"]["status"]}
    if override is not None:
        detail["gateOverride"] = override.reason
    audit(session, stack.tenant_id, stack.project_id, "deploy.plan", "deployment_plan", row.id, detail)
    session.commit()
    return deploy.plan_out(row)


@router.get("/plans")
def list_plans(auth: StackRead, stack_id: str, session: SessionDep, limit: Annotated[int, Query(ge=1, le=50)] = 10) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    rows = session.scalars(
        select(DeploymentPlan).where(DeploymentPlan.stack_id == stack.id).order_by(DeploymentPlan.created_at.desc()).limit(limit)
    ).all()
    return {"items": [deploy.plan_out(r) for r in rows]}


@router.get("/plans/{plan_id}")
def get_plan(auth: StackRead, stack_id: str, plan_id: str, session: SessionDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    row = deploy.get_plan(session, stack, plan_id)
    op = session.scalar(select(DeploymentOperation).where(DeploymentOperation.plan_id == row.id))
    return deploy.plan_out(row) | {"operation": deploy.operation_out(op) if op else None}


@router.post("/plans/{plan_id}/approve")
def approve_plan(
    auth: Deploy,
    idem: Idempotent,
    stack_id: str,
    plan_id: str,
    body: ApproveIn,
    session: SessionDep,
    settings: SettingsDep,
    registry: RegistryDep,
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    row = deploy.approve(session, stack, registry, settings, plan_id, body.hash, auth.user_id)
    audit(session, stack.tenant_id, stack.project_id, "deploy.approve", "deployment_plan", row.id, {"hash": row.hash})
    session.commit()
    return deploy.plan_out(row)


@router.post("/plans/{plan_id}/apply")
async def apply_plan(
    auth: Deploy,
    idem: Idempotent,
    stack_id: str,
    plan_id: str,
    session: SessionDep,
    settings: SettingsDep,
    registry: RegistryDep,
    deps: RuntimeDep,
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    op = await deploy.apply(session, stack, registry, settings, deps, plan_id, auth.user_id)
    audit(session, stack.tenant_id, stack.project_id, "deploy.apply", "deployment_operation", op.id, {"status": op.status})
    session.commit()
    return deploy.operation_out(op)


@router.get("/operations/{operation_id}")
def get_operation(auth: StackRead, stack_id: str, operation_id: str, session: SessionDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    op = session.get(DeploymentOperation, operation_id)
    if op is None or op.stack_id != stack.id:
        raise ProblemError(404, "Operation not found")
    return deploy.operation_out(op)


@router.post("/operations/{operation_id}/verify")
async def verify_operation(
    auth: Deploy, idem: Idempotent, stack_id: str, operation_id: str, session: SessionDep, registry: RegistryDep, deps: RuntimeDep
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    return deploy.operation_out(await deploy.verify(session, stack, registry, deps, operation_id))
