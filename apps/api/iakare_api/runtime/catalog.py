"""The apps a caller may run, for channels and integrations (ADR-0047).

An app appears once it has a release (ADR-0028): a channel lists what was planned, approved and applied, never a
draft or a version saved after it. For each app it says which session values the channel must send: the
`session.*` sources of the released version's bound tool arguments, and the long-term memory's subject key. The
channel learns from the design what to ask its user for, not from code written per app.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.auth import Principal
from iakare_api.models import Project, Release, Stack, StackRevision
from iakare_api.runtime import knowledge
from iakare_core.registry.loader import Registry
from iakare_runtime.executor import NotRunnable, ServingPlan, compile_serving
from iakare_runtime.longterm import DEFAULT_SUBJECT_KEY
from iakare_runtime.tools.mcp_toolkit import bound_arguments

ENV = "local"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value  # SQLite returns naive UTC


def session_values(plan: ServingPlan) -> list[dict[str, Any]]:
    """What the channel must send in `sessionValues`, and what uses each value."""
    uses: dict[str, list[str]] = {}
    required: dict[str, bool] = {}
    for toolkit in plan.toolkits:
        for arg, source in bound_arguments(toolkit.config).items():
            if source.startswith("session."):
                key = source.removeprefix("session.")
                uses.setdefault(key, []).append(f"{toolkit.qid}: argument {arg}")
                required[key] = True  # a tool call bound to it is refused without it
    if plan.longterm is not None:
        key = str(plan.longterm.config.get("subjectKey") or DEFAULT_SUBJECT_KEY)
        uses.setdefault(key, []).append(f"{plan.longterm.qid}: the customer the memory belongs to")
        required.setdefault(key, False)  # without it the memory is not used, the conversation still runs
    return [{"name": k, "required": required[k], "usedBy": sorted(v)} for k, v in sorted(uses.items())]


def _entry(stack: Stack, project: Project, release: Release, row: StackRevision, registry: Registry) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": stack.id,
        "name": stack.name,
        "projectId": project.id,
        "projectName": project.name,
        "revision": release.revision,
        "releaseStatus": release.status,
        "releasedAt": _utc(release.updated_at).isoformat(),
        "invokeUrl": f"/runtime/v1/apps/{stack.id}/invoke",
    }
    try:
        plan = compile_serving(knowledge.revision_spec(row), registry)
    except NotRunnable as exc:  # e.g. a component removed from the registry since the release
        return out | {"runnable": False, "reason": str(exc)[:300], "sessionValues": [], "confirmTools": []}
    confirm = sorted(f"{t.qid}.{name}" for t in plan.toolkits for name in t.config.get("confirmTools") or [])
    return out | {"runnable": True, "reason": None, "sessionValues": session_values(plan), "confirmTools": confirm}


def apps(session: Session, auth: Principal, registry: Registry) -> list[dict[str, Any]]:
    """Released apps of active projects where the caller may run apps (`stack:run`), newest release first."""
    rows = session.execute(
        select(Stack, Project, Release, StackRevision)
        .join(Project, Project.id == Stack.project_id)
        .join(Release, (Release.stack_id == Stack.id) & (Release.environment == ENV))
        .join(StackRevision, (StackRevision.stack_id == Stack.id) & (StackRevision.revision == Release.revision))
        .where(Stack.tenant_id == auth.tenant, Project.status == "active")
        .order_by(Release.updated_at.desc())
    ).all()
    return [
        _entry(stack, project, rel, row, registry)
        for stack, project, rel, row in rows
        if auth.can("stack:run", project.id) and (auth.app_key is None or auth.app_key.stack_id == stack.id)
    ]
