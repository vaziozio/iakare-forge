from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from iakare_api.auth import TenantDesign, TenantRead
from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.idempotency import IdempotentRoute
from iakare_api.models import ValidationRun
from iakare_api.schemas import ValidationOut, ValidationRequest
from iakare_api.services import get_revision, get_stack, parse_document, record_validation, validate
from iakare_core.harness.diagnostics import ValidationReport
from iakare_core.ir.models import StackSpec
from iakare_core.registry.loader import Registry

router = APIRouter(prefix="/api/v1/validations", tags=["validations"], route_class=IdempotentRoute)
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RegistryDep = Annotated[Registry, Depends(get_registry)]


@router.post("")
def run_validation(auth: TenantDesign, body: ValidationRequest, session: SessionDep, registry: RegistryDep) -> ValidationOut:
    """Validate an inline document, a stack draft, or an immutable revision. Persisted when tied to a stack."""
    stack = get_stack(session, auth.tenant, body.stackId) if body.stackId else None
    if body.document is not None:
        spec, notes = parse_document(body.document, registry)
    elif stack is not None:
        content = get_revision(session, stack, body.revision).content if body.revision else stack.draft
        spec, notes = StackSpec.model_validate(content), []
    else:
        raise ProblemError(422, "Nothing to validate", "Provide a document or a stackId.")
    report = validate(spec, registry, notes)
    if stack is None:
        return ValidationOut(id=None, stackId=None, revision=None, report=report)
    run = record_validation(session, auth.tenant, stack, body.revision, report)
    session.commit()
    return ValidationOut(id=run.id, stackId=stack.id, revision=body.revision, report=report)


@router.get("/{validation_id}")
def get_validation(auth: TenantRead, validation_id: str, session: SessionDep) -> ValidationOut:
    run = session.get(ValidationRun, validation_id)
    if run is None or run.tenant_id != auth.tenant:
        raise ProblemError(404, "Validation not found")
    return ValidationOut(id=run.id, stackId=run.stack_id, revision=run.revision, report=ValidationReport.model_validate(run.report))
