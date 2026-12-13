"""Monthly cost budgets (ADR-0045): set, read, alerts and what drives the spend.

Every route needs a role in the tenant (`tenant:read`); the scope decides the rest:
- **Tenant budget:** read and set by an admin of every project.
- **Project or design budget:** read by any role in the project; set by its admins.
"""

from __future__ import annotations

from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.auth import Principal, TenantRead
from iakare_api.deps import get_session
from iakare_api.errors import ProblemError
from iakare_api.models import BudgetAlert, CostBudget, Project, Stack
from iakare_api.runtime import budgets
from iakare_api.services import audit

router = APIRouter(prefix="/api/v1/budgets", tags=["budgets"])
SessionDep = Annotated[Session, Depends(get_session)]
Scope = Literal["tenant", "project", "stack"]


class BudgetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope
    scopeId: str = Field(min_length=1, max_length=64)
    monthlyUsd: float = Field(ge=0, le=10_000_000)
    onReach: Literal["block", "alert"] = "block"
    thresholds: list[float] = Field(default_factory=lambda: list(budgets.DEFAULT_THRESHOLDS), max_length=10)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)

    @field_validator("thresholds")
    @classmethod
    def _fractions(cls, v: list[float]) -> list[float]:
        if any(not 0 < t <= 1.5 for t in v):
            raise ValueError("each threshold is a fraction of the limit, above 0 and at most 1.5")
        return sorted(set(round(t, 4) for t in v))

    @field_validator("timezone")
    @classmethod
    def _zone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("an IANA time zone, such as America/Sao_Paulo or UTC") from exc
        return v


def _allowed(principal: Principal, session: Session, scope: str, scope_id: str, *, write: bool) -> str | None:
    """The scope's project (None for the tenant) after checking the caller's role; 404/403 as elsewhere."""
    project_id = budgets.project_of_scope(session, principal.tenant, scope, scope_id)
    if project_id is None:
        # The tenant's whole spend: admins of every project only, to read and to set.
        principal.check("secrets:manage")
    else:
        principal.check("project:manage" if write else "stack:read", project_id, f"{scope.capitalize()} not found")
    return project_id


def _alerts(session: Session, budget: CostBudget, period: str) -> list[dict[str, object]]:
    rows = session.scalars(
        select(BudgetAlert).where(BudgetAlert.budget_id == budget.id, BudgetAlert.period == period).order_by(BudgetAlert.created_at)
    ).all()
    return [
        {
            "kind": a.kind,
            "threshold": a.threshold,
            "spentUsd": a.spent_usd,
            "limitUsd": a.limit_usd,
            "projectedUsd": a.projected_usd,
            "at": a.created_at.isoformat(),
        }
        for a in rows
    ]


def _read(session: Session, budget: CostBudget) -> dict[str, object]:
    st = budgets.status_of(session, budget)
    budgets.record_alerts(session, st)
    session.commit()
    return st.out() | {"alerts": _alerts(session, budget, st.period.label)}


@router.get("")
def list_budgets(
    principal: TenantRead,
    session: SessionDep,
    scope: Annotated[Scope | None, Query()] = None,
    scope_id: Annotated[str | None, Query(alias="scopeId")] = None,
) -> list[dict[str, object]]:
    """Budgets the caller may read, with this month's spend, projection and alerts."""
    q = select(CostBudget).where(CostBudget.tenant_id == principal.tenant)
    if scope:
        q = q.where(CostBudget.scope == scope)
    if scope_id:
        q = q.where(CostBudget.scope_id == scope_id)
    out = []
    for b in session.scalars(q.order_by(CostBudget.scope, CostBudget.created_at)).all():
        try:
            _allowed(principal, session, b.scope, b.scope_id, write=False)
        except ProblemError:
            continue
        out.append(_read(session, b))
    return out


@router.put("")
def set_budget(principal: TenantRead, body: BudgetIn, session: SessionDep, response: Response) -> dict[str, object]:
    """Create or change the budget of one scope. A budget nests inside its parent's and above its children's."""
    project_id = _allowed(principal, session, body.scope, body.scopeId, write=True)
    budgets.check_nesting(session, principal.tenant, body.scope, body.scopeId, body.monthlyUsd)
    row = session.scalar(
        select(CostBudget).where(
            CostBudget.tenant_id == principal.tenant, CostBudget.scope == body.scope, CostBudget.scope_id == body.scopeId
        )
    )
    created = row is None
    if row is None:
        row = CostBudget(tenant_id=principal.tenant, scope=body.scope, scope_id=body.scopeId)
        session.add(row)
    row.monthly_usd = body.monthlyUsd
    row.on_reach = body.onReach
    row.thresholds = list(body.thresholds)
    row.timezone = body.timezone
    row.updated_by = principal.user_id
    session.flush()
    audit(
        session,
        principal.tenant,
        project_id,
        "budget.create" if created else "budget.update",
        "budget",
        row.id,
        {"scope": body.scope, "monthlyUsd": body.monthlyUsd, "onReach": body.onReach},
    )
    session.commit()
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return _read(session, row)


@router.get("/for-design/{stack_id}")
def budgets_for_design(principal: TenantRead, stack_id: str, session: SessionDep) -> dict[str, object]:
    """The three budgets that apply to one design (its own, its project's, its tenant's), each with whether the caller
    may read and change it. The studio's budget panel reads this. A budget the caller may not read is not shown."""
    stack = session.get(Stack, stack_id)
    if stack is None or stack.tenant_id != principal.tenant or not principal.visible(stack.project_id):
        raise ProblemError(404, "Stack not found")
    project = session.get(Project, stack.project_id)
    tenant_admin = principal.can("secrets:manage")
    scopes: list[dict[str, object]] = []
    for scope, scope_id, name, readable, editable in (
        ("stack", stack.id, stack.name, True, principal.can("project:manage", stack.project_id)),
        ("project", stack.project_id, project.name if project else None, True, principal.can("project:manage", stack.project_id)),
        ("tenant", principal.tenant, principal.tenant, tenant_admin, tenant_admin),
    ):
        row = (
            session.scalar(
                select(CostBudget).where(
                    CostBudget.tenant_id == principal.tenant, CostBudget.scope == scope, CostBudget.scope_id == scope_id
                )
            )
            if readable
            else None
        )
        scopes.append(
            {"scope": scope, "scopeId": scope_id, "name": name, "readable": readable, "canEdit": editable,
             "budget": _read(session, row) if row is not None else None}
        )  # fmt: skip
    return {"scopes": scopes}


def _owned(principal: Principal, session: Session, budget_id: str, *, write: bool) -> CostBudget:
    row = session.get(CostBudget, budget_id)
    if row is None or row.tenant_id != principal.tenant:
        raise ProblemError(404, "Budget not found")
    _allowed(principal, session, row.scope, row.scope_id, write=write)
    return row


@router.delete("/{budget_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_budget(principal: TenantRead, budget_id: str, session: SessionDep) -> Response:
    """Remove a budget (its alerts go with it). Spend records are runs and stay."""
    row = _owned(principal, session, budget_id, write=True)
    project_id = budgets.project_of_scope(session, principal.tenant, row.scope, row.scope_id)
    audit(session, principal.tenant, project_id, "budget.delete", "budget", row.id, {"scope": row.scope})
    session.delete(row)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{budget_id}/drivers")
def budget_drivers(principal: TenantRead, budget_id: str, session: SessionDep) -> dict[str, object]:
    """This month's spend by design, version, model and source, and opportunities found by fixed rules."""
    row = _owned(principal, session, budget_id, write=False)
    return budgets.drivers(session, row)
