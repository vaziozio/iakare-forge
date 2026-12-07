from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from evalmesh_api.config import Settings
from evalmesh_api.deps import get_session, get_settings_dep
from evalmesh_api.errors import ProblemError
from evalmesh_api.models import Project, Stack
from evalmesh_api.schemas import ProjectCreate, ProjectOut, StackSummary
from evalmesh_api.services import audit, get_project, to_summary

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def _out(p: Project) -> ProjectOut:
    return ProjectOut(id=p.id, name=p.name, description=p.description, createdAt=p.created_at)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectCreate, session: SessionDep, settings: SettingsDep) -> ProjectOut:
    project = Project(tenant_id=settings.tenant_id, name=body.name, description=body.description)
    session.add(project)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        raise ProblemError(409, "Project name already exists") from exc
    audit(session, settings.tenant_id, project.id, "project.create", "project", project.id)
    session.commit()
    return _out(project)


@router.get("")
def list_projects(session: SessionDep, settings: SettingsDep) -> list[ProjectOut]:
    rows = session.scalars(select(Project).where(Project.tenant_id == settings.tenant_id).order_by(Project.created_at)).all()
    return [_out(p) for p in rows]


@router.get("/{project_id}/stacks")
def list_stacks(project_id: str, session: SessionDep, settings: SettingsDep) -> list[StackSummary]:
    get_project(session, settings.tenant_id, project_id)
    rows = session.scalars(
        select(Stack).where(Stack.tenant_id == settings.tenant_id, Stack.project_id == project_id).order_by(Stack.updated_at.desc())
    ).all()
    return [to_summary(s) for s in rows]
