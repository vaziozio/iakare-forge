"""HITL actions (ADR-0034): work that waits on a person, across every project of the tenant. Read-only: saving a
review goes through the dataset upload route, which validates, versions and audits it."""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.auth import EndUser, StackEdit, StackRead, TenantRead
from iakare_api.config import Settings
from iakare_api.deps import get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.models import ChunkRow, Document, EvalDataset, KnowledgeBase, Project, Stack
from iakare_api.runtime import evaluation
from iakare_core.evaluation.assertions import fold
from iakare_runtime.vector import EVERYONE

router = APIRouter(prefix="/api/v1/review", tags=["review"])

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]

MAX_PASSAGES = 3


def _dataset(session: Session, tenant: str, dataset_id: str) -> tuple[EvalDataset, Stack, Project]:
    row = session.get(EvalDataset, dataset_id)
    stack = session.get(Stack, row.stack_id) if row else None
    project = session.get(Project, stack.project_id) if stack else None
    if row is None or stack is None or project is None or stack.tenant_id != tenant:
        raise ProblemError(404, "Dataset not found")
    return row, stack, project


def _where(stack: Stack, project: Project) -> dict[str, str]:
    return {"projectId": project.id, "projectName": project.name, "stackId": stack.id, "stackName": stack.name}


@router.get("/queue")
def queue(auth: TenantRead, session: SessionDep) -> dict[str, Any]:
    """Items waiting on a person. Golden sets: the latest version of each dataset with generated, unreviewed cases."""
    rows = session.execute(
        select(EvalDataset, Stack, Project)
        .join(Stack, Stack.id == EvalDataset.stack_id)
        .join(Project, Project.id == Stack.project_id)
        .where(Stack.tenant_id == auth.tenant, Project.status == "active")  # ADR-0036: inactive projects are hidden
        .order_by(EvalDataset.stack_id, EvalDataset.name, EvalDataset.version.desc())
    ).all()
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row, stack, project in rows:
        if (row.stack_id, row.name) in seen:
            continue  # an older version: the newest one supersedes it
        seen.add((row.stack_id, row.name))
        if row.status == "inactive":
            continue  # ADR-0048: set aside, nothing waits on a person
        if not auth.can("stack:edit", project.id):
            continue  # reviewing saves a new version: editors only
        out = evaluation.dataset_out(row)
        if out["unreviewedGenerated"]:
            items.append(
                {"kind": "golden_set", "datasetId": row.id, "name": row.name, "version": row.version}
                | _where(stack, project)
                | {"cases": out["cases"], "unreviewed": out["unreviewedGenerated"], "createdAt": out["createdAt"]}
            )
    items.sort(key=lambda i: i["createdAt"], reverse=True)
    return {"items": items, "notIncluded": ["deployment approvals", "tool confirmations"]}


@router.get("/golden-sets/{dataset_id}")
def golden_set(auth: StackRead, dataset_id: str, session: SessionDep) -> dict[str, Any]:
    row, stack, project = _dataset(session, auth.tenant, dataset_id)
    cases = evaluation.dataset_cases(row)
    latest = session.scalar(
        select(EvalDataset.version)
        .where(EvalDataset.stack_id == row.stack_id, EvalDataset.name == row.name)
        .order_by(EvalDataset.version.desc())
        .limit(1)
    )
    return (
        evaluation.dataset_out(row)
        | _where(stack, project)
        | {"latestVersion": latest, "items": [c.model_dump(mode="json", exclude_defaults=True) for c in cases]}
    )


@router.get("/golden-sets/{dataset_id}/sources")
def sources(
    auth: StackEdit,
    dataset_id: str,
    session: SessionDep,
    principal: EndUser,
    case_id: Annotated[str, Query(alias="caseId", min_length=1, max_length=80)],
) -> dict[str, Any]:
    """Passages of the case's relevant documents that contain its expected text as whole words. Plain matching on the indexed chunks:
    no model, nothing sent anywhere. Documents the reviewer may not read are counted, never shown."""
    row, stack, _ = _dataset(session, auth.tenant, dataset_id)
    case = next((c for c in evaluation.dataset_cases(row) if c.id == case_id), None)
    if case is None:
        raise ProblemError(404, "Case not found")
    expect = case.turns[0].expect
    terms = [t for t in expect.answerContains if t.strip()] or ([expect.expectedAnswer] if expect.expectedAnswer else [])
    wanted = {fold(d) for d in expect.relevantDocuments}
    out: dict[str, Any] = {"caseId": case.id, "terms": terms, "documents": [], "hidden": 0, "missing": [], "passages": []}
    if not wanted:
        return out
    docs = session.scalars(
        select(Document)
        .join(KnowledgeBase, KnowledgeBase.id == Document.kb_id)
        .where(KnowledgeBase.stack_id == stack.id, Document.status == "indexed")
    ).all()
    readable: list[Document] = []
    found: set[str] = set()
    for d in docs:
        if fold(d.filename) in wanted or fold(d.id) in wanted:
            found |= {fold(d.filename), fold(d.id)}
            if EVERYONE in d.acl or principal in d.acl:
                readable.append(d)
            else:
                out["hidden"] += 1
    out["documents"] = [d.filename for d in readable]
    out["missing"] = sorted(n for n in expect.relevantDocuments if fold(n) not in found)
    if not readable or not terms:
        return out
    # Whole words only: "22" must not match inside "1,220" or "122K".
    patterns = [re.compile(rf"(?<!\w){re.escape(fold(t))}(?!\w)") for t in terms]
    names = {d.id: d.filename for d in readable}
    chunks = session.scalars(select(ChunkRow).where(ChunkRow.document_id.in_(names)).order_by(ChunkRow.document_id, ChunkRow.ordinal)).all()
    scored = []
    for c in chunks:
        text = fold(c.text)
        matched = [t for t, pat in zip(terms, patterns, strict=True) if pat.search(text)]
        if matched:
            scored.append((len(matched), c, matched))
    scored.sort(key=lambda s: -s[0])  # stable: document order among equals
    out["passages"] = [
        {"document": names[c.document_id], "page": c.page, "ordinal": c.ordinal, "matched": matched, "text": c.text}
        for _, c, matched in scored[:MAX_PASSAGES]
    ]
    return out
