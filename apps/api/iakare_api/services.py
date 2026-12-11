"""Stack lifecycle: draft (mutable, optimistic concurrency) -> immutable revisions (spec 03)."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from iakare_api.db import ACTOR_KEY, VIA_KEY
from iakare_api.errors import ProblemError
from iakare_api.models import AuditEvent, Project, Stack, StackRevision, Tenant, ValidationRun
from iakare_api.schemas import RevisionOut, StackOut, StackSummary
from iakare_core.harness.diagnostics import ValidationReport
from iakare_core.harness.validate import schema_error_diagnostics, validate_stack
from iakare_core.ir.canonical import content_hash, semantic_hash
from iakare_core.ir.migrate import MigrationError, parse_stack
from iakare_core.ir.models import Metadata, StackSpec
from iakare_core.registry.loader import Registry
from iakare_core.security.secrets import find_inline_secrets

SYSTEM_ACTOR = "system"  # audit events from the worker, the scorer or a script: no request, no user


def port_kind_resolver(registry: Registry):  # type: ignore[no-untyped-def]
    def resolve(ref: str, port: str) -> str | None:
        m = registry.get(ref)
        p = m.port(port) if m else None
        return p.kind.value if p else None

    return resolve


def parse_document(doc: dict[str, Any], registry: Registry) -> tuple[StackSpec, list[str]]:
    """Parse/upgrade an untrusted mapping. Raises 422 problem with sanitized schema errors."""
    try:
        stack, notes = parse_stack(doc, port_kind_resolver(registry))
    except MigrationError as exc:
        raise ProblemError(422, "Unsupported document", str(exc)) from exc
    except ValidationError as exc:
        diags = [d.model_dump(mode="json") for d in schema_error_diagnostics(exc)]
        raise ProblemError(422, "Document does not match the IR schema", "See diagnostics.", extra={"diagnostics": diags}) from exc
    # Inline secrets are rejected at the boundary: they must never be persisted (AGENTS.md).
    secret_paths: list[str] = []
    for n in stack.nodes:
        secret_paths += [f"nodes.{n.id}.config.{p}" for p in find_inline_secrets(n.config)]
    secret_paths += [f"requirements.{p}" for p in find_inline_secrets(stack.requirements)]
    secret_paths += [f"runtime.{p}" for p in find_inline_secrets(stack.runtime)]

    def scan_sg(sgs: list[Any], prefix: str) -> None:
        for sg in sgs:
            for n in sg.nodes:
                secret_paths.extend(f"{prefix}{sg.id}/{n.id}.config.{p}" for p in find_inline_secrets(n.config))
            secret_paths.extend(f"{prefix}{sg.id}.parameters.{p}" for p in find_inline_secrets(sg.parameters))
            scan_sg(sg.subgraphs, f"{prefix}{sg.id}/")

    scan_sg(stack.subgraphs, "subgraphs.")
    if secret_paths:
        raise ProblemError(
            422,
            "Inline secrets are not allowed",
            "Replace secret values with secret:// references.",
            type_="https://iakare.dev/problems/inline-secret",
            extra={"paths": sorted(secret_paths)[:50]},
        )
    return stack, notes


def get_project(session: Session, tenant: str, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None or project.tenant_id != tenant:
        raise ProblemError(404, "Project not found")
    return project


def get_stack(session: Session, tenant: str, stack_id: str) -> Stack:
    stack = session.get(Stack, stack_id)
    if stack is None or stack.tenant_id != tenant:
        raise ProblemError(404, "Stack not found")
    return stack


def ensure_tenant(session: Session, tenant: str) -> None:
    """The tenant's row (ADR-0032), created with its first audited change; the worker lists tenants from it."""
    if session.get(Tenant, tenant) is not None:
        return
    try:
        with session.begin_nested():
            session.add(Tenant(id=tenant, name=tenant))
    except IntegrityError:
        pass  # created meanwhile by another request


def audit(
    session: Session,
    tenant: str,
    project_id: str | None,
    action: str,
    target_type: str,
    target_id: str,
    detail: dict[str, Any] | None = None,
) -> None:
    ensure_tenant(session, tenant)
    session.add(
        AuditEvent(
            tenant_id=tenant,
            project_id=project_id,
            actor=session.info.get(ACTOR_KEY, SYSTEM_ACTOR),
            via=session.info.get(VIA_KEY, "system"),
            action=action,
            target_type=target_type,
            target_id=target_id,
            detail=detail or {},
        )
    )


def to_out(stack: Stack) -> StackOut:
    return StackOut(
        id=stack.id,
        projectId=stack.project_id,
        name=stack.name,
        draft=stack.draft,
        draftVersion=stack.draft_version,
        semanticHash=stack.draft_semantic_hash,
        latestRevision=stack.latest_revision,
        updatedAt=stack.updated_at,
    )


def to_summary(stack: Stack) -> StackSummary:
    return StackSummary(
        id=stack.id,
        projectId=stack.project_id,
        name=stack.name,
        draftVersion=stack.draft_version,
        latestRevision=stack.latest_revision,
        updatedAt=stack.updated_at,
    )


def create_stack(session: Session, tenant: str, project: Project, spec: StackSpec, name: str | None = None) -> Stack:
    spec.metadata.project = project.id
    spec.metadata.revision = 0
    stack = Stack(
        tenant_id=tenant,
        project_id=project.id,
        name=name or spec.metadata.name,
        draft=spec.model_dump(mode="json"),
        draft_version=1,
        draft_semantic_hash=semantic_hash(spec),
        latest_revision=0,
    )
    session.add(stack)
    session.flush()
    spec.metadata.id = stack.id
    stack.draft = spec.model_dump(mode="json")
    audit(session, tenant, project.id, "stack.create", "stack", stack.id, {"semanticHash": stack.draft_semantic_hash})
    return stack


def empty_spec(name: str) -> StackSpec:
    return StackSpec(metadata=Metadata(name=name))


def update_draft(session: Session, tenant: str, stack: Stack, spec: StackSpec, if_match: str | None) -> Stack:
    if if_match is None:
        raise ProblemError(428, "If-Match header required", "Send the current draftVersion as If-Match to avoid lost updates.")
    expected = if_match.strip().strip("W/").strip('"')
    if expected != str(stack.draft_version):
        raise ProblemError(
            412,
            "Draft was modified concurrently",
            "Reload the stack and re-apply your changes.",
            extra={"currentDraftVersion": stack.draft_version},
        )
    spec.metadata.id = stack.id
    spec.metadata.project = stack.project_id
    spec.metadata.revision = stack.latest_revision
    stack.draft = spec.model_dump(mode="json")
    stack.name = spec.metadata.name
    stack.draft_semantic_hash = semantic_hash(spec)
    stack.draft_version += 1
    audit(session, tenant, stack.project_id, "stack.draft.update", "stack", stack.id, {"draftVersion": stack.draft_version})
    return stack


def latest_revision_row(session: Session, stack: Stack) -> StackRevision | None:
    if stack.latest_revision == 0:
        return None
    return session.scalar(select(StackRevision).where(StackRevision.stack_id == stack.id, StackRevision.revision == stack.latest_revision))


def revision_out(row: StackRevision, include_content: bool, created: bool = True) -> RevisionOut:
    return RevisionOut(
        stackId=row.stack_id,
        revision=row.revision,
        semanticHash=row.semantic_hash,
        contentHash=row.content_hash,
        registryVersion=row.registry_version,
        message=row.message,
        createdAt=row.created_at,
        content=row.content if include_content else None,
        created=created,
    )


def commit_revision(session: Session, tenant: str, stack: Stack, registry: Registry, message: str | None) -> tuple[StackRevision, bool]:
    spec = StackSpec.model_validate(stack.draft)
    c_hash = content_hash(spec)
    latest = latest_revision_row(session, stack)
    if latest is not None and latest.content_hash == c_hash:
        return latest, False  # idempotent: nothing changed since the last revision
    number = stack.latest_revision + 1
    spec.metadata.revision = number
    row = StackRevision(
        tenant_id=tenant,
        project_id=stack.project_id,
        stack_id=stack.id,
        revision=number,
        content=spec.model_dump(mode="json"),
        semantic_hash=semantic_hash(spec),
        content_hash=c_hash,
        registry_version=registry.version,
        message=message,
    )
    session.add(row)
    stack.latest_revision = number
    stack.draft = spec.model_dump(mode="json")
    audit(
        session,
        tenant,
        stack.project_id,
        "stack.revision.create",
        "stack",
        stack.id,
        {"revision": number, "semanticHash": row.semantic_hash},
    )
    return row, True


def get_revision(session: Session, stack: Stack, revision: int) -> StackRevision:
    row = session.scalar(select(StackRevision).where(StackRevision.stack_id == stack.id, StackRevision.revision == revision))
    if row is None:
        raise ProblemError(404, "Revision not found")
    return row


def record_validation(session: Session, tenant: str, stack: Stack | None, revision: int | None, report: ValidationReport) -> ValidationRun:
    run = ValidationRun(
        tenant_id=tenant,
        project_id=stack.project_id if stack else None,
        stack_id=stack.id if stack else None,
        revision=revision,
        semantic_hash=report.semanticHash,
        status=report.status,
        report=report.model_dump(mode="json"),
    )
    session.add(run)
    return run


def validate(spec: StackSpec, registry: Registry, notes: list[str] | None = None) -> ValidationReport:
    return validate_stack(spec, registry, notes)
