from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.auth import StackEdit, StackRead, TenantDesign
from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.idempotency import Idempotent, IdempotentRoute
from iakare_api.models import StackRevision
from iakare_api.schemas import DraftUpdate, ImportRequest, ImportResult, RevisionCreate, RevisionDiff, RevisionOut, StackCreate, StackOut
from iakare_api.services import (
    audit,
    commit_revision,
    create_stack,
    empty_spec,
    get_project,
    get_revision,
    get_stack,
    parse_document,
    revision_out,
    to_out,
    update_draft,
    validate,
)
from iakare_core.ir.diff import diff_specs
from iakare_core.ir.models import StackSpec
from iakare_core.ir.yaml_io import DocumentError, dump_json, dump_yaml, load_document
from iakare_core.registry.loader import Registry

router = APIRouter(prefix="/api/v1/stacks", tags=["stacks"], route_class=IdempotentRoute)
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RegistryDep = Annotated[Registry, Depends(get_registry)]


def _etag(response: Response, version: int) -> None:
    response.headers["ETag"] = f'"{version}"'


@router.post("", status_code=status.HTTP_201_CREATED)
def create(
    auth: TenantDesign, idem: Idempotent, body: StackCreate, response: Response, session: SessionDep, registry: RegistryDep
) -> StackOut:
    project = get_project(session, auth.tenant, body.projectId)
    auth.check("stack:edit", project.id, "Project not found")
    if body.document is not None:
        spec, _ = parse_document(body.document, registry)
    else:
        spec = empty_spec(body.name or "untitled")
    stack = create_stack(session, auth.tenant, project, spec, body.name)
    session.commit()
    _etag(response, stack.draft_version)
    return to_out(stack)


@router.post("/import", status_code=status.HTTP_201_CREATED)
def import_stack(
    auth: TenantDesign, idem: Idempotent, body: ImportRequest, response: Response, session: SessionDep, registry: RegistryDep
) -> ImportResult:
    project = get_project(session, auth.tenant, body.projectId)
    auth.check("stack:edit", project.id, "Project not found")
    try:
        doc = load_document(body.content, body.format)
    except DocumentError as exc:
        raise ProblemError(422, "Cannot parse document", str(exc)) from exc
    spec, notes = parse_document(doc, registry)
    if notes:
        spec.provenance.notes = notes
    stack = create_stack(session, auth.tenant, project, spec, body.name)
    audit(session, auth.tenant, project.id, "stack.import", "stack", stack.id, {"migrated": bool(notes)})
    session.commit()
    _etag(response, stack.draft_version)
    report = validate(StackSpec.model_validate(stack.draft), registry, notes)
    return ImportResult(stack=to_out(stack), migrationNotes=notes, validation=report)


@router.get("/{stack_id}")
def get(auth: StackRead, stack_id: str, response: Response, session: SessionDep) -> StackOut:
    stack = get_stack(session, auth.tenant, stack_id)
    _etag(response, stack.draft_version)
    return to_out(stack)


@router.put("/{stack_id}/draft")
def put_draft(
    auth: StackEdit,
    stack_id: str,
    body: DraftUpdate,
    response: Response,
    session: SessionDep,
    registry: RegistryDep,
    if_match: Annotated[str | None, Header()] = None,
) -> StackOut:
    stack = get_stack(session, auth.tenant, stack_id)
    spec, _ = parse_document(body.document, registry)
    update_draft(session, auth.tenant, stack, spec, if_match)
    session.commit()
    _etag(response, stack.draft_version)
    return to_out(stack)


@router.post("/{stack_id}/revisions")
def create_revision(
    auth: StackEdit, idem: Idempotent, stack_id: str, body: RevisionCreate, response: Response, session: SessionDep, registry: RegistryDep
) -> RevisionOut:
    stack = get_stack(session, auth.tenant, stack_id)
    row, created = commit_revision(session, auth.tenant, stack, registry, body.message)
    session.commit()
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return revision_out(row, include_content=False, created=created)


@router.get("/{stack_id}/revisions")
def list_revisions(auth: StackRead, stack_id: str, session: SessionDep) -> list[RevisionOut]:
    stack = get_stack(session, auth.tenant, stack_id)
    rows = session.scalars(select(StackRevision).where(StackRevision.stack_id == stack.id).order_by(StackRevision.revision.desc())).all()
    return [revision_out(r, include_content=False) for r in rows]


@router.get("/{stack_id}/revisions/{revision}")
def read_revision(auth: StackRead, stack_id: str, revision: int, session: SessionDep) -> RevisionOut:
    stack = get_stack(session, auth.tenant, stack_id)
    return revision_out(get_revision(session, stack, revision), include_content=True)


@router.get("/{stack_id}/diff")
def diff(
    auth: StackRead,
    stack_id: str,
    session: SessionDep,
    from_: Annotated[int | None, Query(alias="from", ge=1)] = None,
    to: Annotated[str, Query(pattern=r"^(draft|[1-9][0-9]*)$")] = "draft",
) -> RevisionDiff:
    """What changed between two versions, or between a version and the server draft (ADR-0035)."""
    stack = get_stack(session, auth.tenant, stack_id)
    base = from_ or stack.latest_revision
    if not base:
        raise ProblemError(404, "No saved version", "Save a version first: there is nothing to compare the draft with.")
    before = StackSpec.model_validate(get_revision(session, stack, base).content)
    to_revision = None if to == "draft" else int(to)
    after = StackSpec.model_validate(get_revision(session, stack, to_revision).content if to_revision else stack.draft)
    result = diff_specs(before, after)
    return RevisionDiff(**result.model_dump(), fromRevision=base, toRevision=to_revision)


@router.get("/{stack_id}/export")
def export(
    auth: StackRead,
    stack_id: str,
    session: SessionDep,
    revision: Annotated[int | None, Query(ge=1)] = None,
    format: Annotated[Literal["yaml", "json"], Query()] = "yaml",
) -> Response:
    stack = get_stack(session, auth.tenant, stack_id)
    content = get_revision(session, stack, revision).content if revision else stack.draft
    # Re-validate through the model so exports are always canonical v2 and secret-free by construction.
    data = StackSpec.model_validate(content).model_dump(mode="json")
    body = dump_json(data) if format == "json" else dump_yaml(data)
    media = "application/json" if format == "json" else "application/yaml"
    suffix = f"-r{revision}" if revision else "-draft"
    filename = f"{stack.name}{suffix}.{format}".replace('"', "").replace(" ", "_")
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})
