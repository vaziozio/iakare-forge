from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from iakare_api.auth import NewProject, ProjectManage, StackRead, TenantRead
from iakare_api.config import Settings
from iakare_api.deps import get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.models import Project, Stack
from iakare_api.runtime import quality
from iakare_api.schemas import ProjectCreate, ProjectOut, ProjectStatusUpdate, StackSummary
from iakare_api.services import audit, get_project, to_summary
from iakare_core.deploy import ReleasePolicy

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def _out(p: Project) -> ProjectOut:
    status = "inactive" if p.status == "inactive" else "active"
    return ProjectOut(id=p.id, name=p.name, description=p.description, status=status, createdAt=p.created_at)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(auth: NewProject, body: ProjectCreate, session: SessionDep) -> ProjectOut:
    project = Project(tenant_id=auth.tenant, name=body.name, description=body.description)
    session.add(project)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ProblemError(409, "Project name already exists") from exc
    audit(session, auth.tenant, project.id, "project.create", "project", project.id)
    session.commit()
    return _out(project)


@router.get("")
def list_projects(
    auth: TenantRead, session: SessionDep, include_inactive: Annotated[bool, Query(alias="includeInactive")] = False
) -> list[ProjectOut]:
    """The projects this user can see. Inactive ones (ADR-0036) only on request."""
    query = select(Project).where(Project.tenant_id == auth.tenant)
    if not include_inactive:
        query = query.where(Project.status == "active")
    rows = session.scalars(query.order_by(Project.created_at)).all()
    return [_out(p) for p in rows if auth.visible(p.id)]


@router.patch("/{project_id}")
def set_project_status(auth: ProjectManage, project_id: str, body: ProjectStatusUpdate, session: SessionDep) -> ProjectOut:
    """Make a project inactive (hidden from the project list and the review queue) or active again. Nothing is
    deleted: its designs, documents, runs and evaluations stay, and links to its designs keep working."""
    project = get_project(session, auth.tenant, project_id)
    if project.status != body.status:
        project.status = body.status
        action = "project.deactivate" if body.status == "inactive" else "project.activate"
        audit(session, auth.tenant, project.id, action, "project", project.id)
        session.commit()
    return _out(project)


@router.get("/{project_id}/release-policy")
def get_release_policy(auth: StackRead, project_id: str, session: SessionDep) -> dict[str, Any]:
    """The evaluation bar a version of this project must pass to be released (ADR-0046); null: no bar."""
    project = get_project(session, auth.tenant, project_id)
    return {"projectId": project.id, "policy": project.release_policy, "canEdit": auth.can("project:manage", project.id)}


@router.put("/{project_id}/release-policy")
def set_release_policy(auth: ProjectManage, project_id: str, body: ReleasePolicy, session: SessionDep) -> dict[str, Any]:
    """Project admins only: whoever edits a design or runs an evaluation cannot lower the bar for their own release."""
    project = get_project(session, auth.tenant, project_id)
    project.release_policy = body.model_dump(mode="json")
    audit(session, auth.tenant, project.id, "project.release_policy.set", "project", project.id, project.release_policy)
    session.commit()
    return {"projectId": project.id, "policy": project.release_policy, "canEdit": True}


@router.delete("/{project_id}/release-policy")
def clear_release_policy(auth: ProjectManage, project_id: str, session: SessionDep) -> dict[str, Any]:
    project = get_project(session, auth.tenant, project_id)
    if project.release_policy is not None:
        project.release_policy = None
        audit(session, auth.tenant, project.id, "project.release_policy.clear", "project", project.id)
        session.commit()
    return {"projectId": project.id, "policy": None, "canEdit": True}


@router.get("/{project_id}/quality")
def project_quality(auth: StackRead, project_id: str, session: SessionDep) -> dict[str, Any]:
    """The project's golden sets with every version (active or not), the evaluations run on them and the evidence each
    release relied on (ADR-0048). Read only."""
    project = get_project(session, auth.tenant, project_id)
    return quality.overview(session, project, auth.can("project:manage", project.id))


@router.get("/{project_id}/stacks")
def list_stacks(auth: StackRead, project_id: str, session: SessionDep) -> list[StackSummary]:
    get_project(session, auth.tenant, project_id)
    rows = session.scalars(
        select(Stack).where(Stack.tenant_id == auth.tenant, Stack.project_id == project_id).order_by(Stack.updated_at.desc())
    ).all()
    return [to_summary(s) for s in rows]
