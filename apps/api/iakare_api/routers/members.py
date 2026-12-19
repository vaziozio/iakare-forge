"""Members of a tenant (ADR-0055): who has which role, granted and removed from the studio.

Only an admin of every project manages members (`members:manage`). A role goes to a person who has signed in at least
once: they are found by the exact email their identity provider gave (ignored when it says the email is unverified)
or by their user id. Nobody is invited by email before they exist, so a typo cannot hand a role to a stranger.
Every grant and removal is audited; the last admin of every project cannot be removed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iakare_api.auth import ROLES, MembersManage
from iakare_api.deps import get_session
from iakare_api.errors import ProblemError
from iakare_api.idempotency import Idempotent, IdempotentRoute
from iakare_api.models import BrowserSession, Membership, Project, Tenant, User
from iakare_api.services import audit

SessionDep = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1/members", tags=["members"], route_class=IdempotentRoute)
WAITING_MAX = 50


class MemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str | None = Field(default=None, min_length=3, max_length=320)
    userId: str | None = Field(default=None, min_length=1, max_length=36)
    role: Literal["viewer", "editor", "operator", "admin"]
    projectId: str | None = Field(default=None, max_length=36)  # None: every project

    @model_validator(mode="after")
    def one_person(self) -> MemberIn:
        if (self.email is None) == (self.userId is None):
            raise ValueError("give either email or userId")
        return self


def _iso(at: datetime | None) -> str | None:
    if at is None:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()  # SQLite returns naive UTC


def _person(u: User, last: datetime | None) -> dict[str, Any]:
    return {"userId": u.id, "name": u.name, "email": u.email, "subject": u.subject, "lastSignInAt": _iso(last)}


def _single_tenant(request: Request) -> bool:
    """Whether this installation has one tenant: only then are people without a role listed (no other tenant's users)."""
    with request.app.state.db.worker() as s:
        return int(s.scalar(select(func.count()).select_from(Tenant)) or 0) <= 1


@router.get("")
def list_members(auth: MembersManage, request: Request, session: SessionDep) -> dict[str, Any]:
    """Every person with a role in this tenant, their roles, and when they last signed in to the studio."""
    settings = request.app.state.settings
    projects = {p.id: p.name for p in session.scalars(select(Project).where(Project.tenant_id == auth.tenant))}
    rows = session.execute(
        select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.tenant_id == auth.tenant)
    ).all()
    last = dict(session.execute(select(BrowserSession.user_id, func.max(BrowserSession.created_at)).group_by(BrowserSession.user_id)).all())
    people: dict[str, dict[str, Any]] = {}
    for m, u in rows:
        person = people.setdefault(u.id, _person(u, last.get(u.id)) | {"roles": []})
        person["roles"].append(
            {
                "id": m.id,
                "role": m.role,
                "projectId": m.project_id,
                "projectName": projects.get(m.project_id) if m.project_id else None,
                "grantedBy": m.created_by,
                "grantedAt": _iso(m.created_at),
            }
        )
    waiting: list[dict[str, Any]] | None = None
    if settings.auth_mode == "oidc" and _single_tenant(request):
        with_role = select(Membership.user_id)
        candidates = session.scalars(select(User).where(User.id.not_in(with_role)).order_by(User.created_at.desc()).limit(WAITING_MAX))
        waiting = [_person(u, last.get(u.id)) for u in candidates]
    order = {r: i for i, r in enumerate(reversed(ROLES))}
    items = sorted(people.values(), key=lambda p: (min(order[r["role"]] for r in p["roles"]), (p["name"] or p["email"] or "").lower()))
    return {
        "mode": settings.auth_mode,
        "items": items,
        "waiting": waiting,  # None: not listed (local mode, or several tenants on this installation)
        "projects": [{"id": k, "name": v} for k, v in sorted(projects.items(), key=lambda i: i[1].lower())],
    }


def _find(session: Session, request: Request, body: MemberIn) -> User:
    settings = request.app.state.settings
    if body.userId is not None:
        user = session.get(User, body.userId)
        if user is None:
            raise ProblemError(404, "No such person", "No one with this id has signed in.")
        return user
    email = str(body.email).strip().lower()
    q = select(User).where(func.lower(User.email) == email)
    if settings.oidc_issuer:
        q = q.where(User.issuer == settings.oidc_issuer)
    found = list(session.scalars(q.limit(3)))
    if not found:
        raise ProblemError(
            404, "No one has signed in with this email", "Ask them to sign in once (they will see “no role yet”), then add them."
        )
    if len(found) > 1:
        raise ProblemError(409, "Several people use this email", "Pick the person from the list instead (by their id).")
    return found[0]


@router.post("", status_code=status.HTTP_201_CREATED)
def grant(auth: MembersManage, idem: Idempotent, body: MemberIn, request: Request, session: SessionDep) -> dict[str, Any]:
    """Give a person a role in one project or in every project. Granting a role they already hold changes nothing."""
    if request.app.state.settings.auth_mode != "oidc":
        raise ProblemError(409, "Local mode", "Local mode has one user, admin of everything. Members apply to OIDC mode.")
    user = _find(session, request, body)
    if body.projectId is not None:
        project = session.get(Project, body.projectId)
        if project is None or project.tenant_id != auth.tenant:
            raise ProblemError(404, "Project not found")
    scope = Membership.project_id.is_(None) if body.projectId is None else Membership.project_id == body.projectId
    existing = session.scalar(
        select(Membership).where(Membership.tenant_id == auth.tenant, Membership.user_id == user.id, scope, Membership.role == body.role)
    )
    if existing is not None:
        return {"id": existing.id, "userId": user.id, "role": existing.role, "projectId": existing.project_id, "created": False}
    row = Membership(tenant_id=auth.tenant, user_id=user.id, project_id=body.projectId, role=body.role, created_by=auth.user_id)
    session.add(row)
    session.flush()
    audit(session, auth.tenant, body.projectId, "membership.grant", "user", user.id, {"role": body.role, "scope": body.projectId or "*"})
    session.commit()
    return {"id": row.id, "userId": user.id, "role": row.role, "projectId": row.project_id, "created": True}


@router.delete("/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke(auth: MembersManage, membership_id: str, session: SessionDep) -> None:
    """Remove one role. Access ends at the person's next request. The last admin of every project stays."""
    row = session.get(Membership, membership_id)
    if row is None or row.tenant_id != auth.tenant:
        raise ProblemError(404, "Role not found")
    if row.role == "admin" and row.project_id is None:
        others = session.scalar(
            select(func.count()).where(
                Membership.tenant_id == auth.tenant,
                Membership.role == "admin",
                Membership.project_id.is_(None),
                Membership.id != row.id,
            )
        )
        if not others:
            raise ProblemError(409, "Last administrator", "Grant admin in every project to someone else first.")
    audit(
        session, auth.tenant, row.project_id, "membership.revoke", "user", row.user_id, {"role": row.role, "scope": row.project_id or "*"}
    )
    session.delete(row)
    session.commit()
