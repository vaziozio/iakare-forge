"""Offline agent evaluation endpoints (ADR-0018): datasets, runs, reports and the gate."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.auth import ProjectManage, StackEdit, StackRead
from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.idempotency import Idempotent, IdempotentRoute
from iakare_api.models import EvalDataset, EvalRun
from iakare_api.routers.wizard import PlannerIn, planner_access
from iakare_api.runtime import evaluation, feedback, knowledge, scoring, transcripts
from iakare_api.runtime import golden as golden_api
from iakare_api.runtime.deps import RuntimeDeps, get_runtime
from iakare_api.services import audit, get_stack
from iakare_core.evaluation import files, golden
from iakare_core.evaluation.models import DATASET_NAME, MAX_DATASET_BYTES
from iakare_core.evaluation.report import RunConfig, junit
from iakare_core.registry.loader import Registry

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RegistryDep = Annotated[Registry, Depends(get_registry)]

router = APIRouter(prefix="/api/v1/stacks/{stack_id}/eval", tags=["evaluation"], route_class=IdempotentRoute)
RuntimeDep = Annotated[RuntimeDeps, Depends(get_runtime)]
MEDIA = {
    "json": "application/json",
    "jsonl": "application/x-ndjson",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


async def _body_bytes(request: Request) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_DATASET_BYTES:
            raise ProblemError(413, "Dataset too large", f"The limit is {MAX_DATASET_BYTES} bytes.")
        chunks.append(part)
    return b"".join(chunks)


async def _body_text(request: Request) -> str:
    chunks: list[bytes] = []
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_DATASET_BYTES:
            raise ProblemError(413, "Dataset too large", f"The limit is {MAX_DATASET_BYTES} bytes.")
        chunks.append(part)
    try:
        return b"".join(chunks).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProblemError(422, "Invalid dataset", "The dataset must be UTF-8 text (JSONL).") from None


@router.post("/datasets", status_code=status.HTTP_201_CREATED)
async def upload_dataset(
    auth: StackEdit,
    idem: Idempotent,
    stack_id: str,
    request: Request,
    session: SessionDep,
    response: Response,
    name: Annotated[str, Query(min_length=1, max_length=80)],
    format: files.Format = "jsonl",
) -> dict[str, Any]:
    """The body is the file itself (JSONL by default; JSON, CSV or Excel with `format`, ADR-0030). Validated as a
    whole: on any error nothing is stored."""
    stack = get_stack(session, auth.tenant, stack_id)
    if not DATASET_NAME.match(name):
        raise ProblemError(422, "Invalid dataset name", "Use letters, digits, space, '_', '.' or '-' (up to 80).")
    try:
        row, created = evaluation.add_file(session, stack, name, await _body_bytes(request), format)
    except RuntimeError as exc:  # Excel without its XML protection: refused, never parsed unsafely
        raise ProblemError(503, "Excel import unavailable", str(exc)) from None
    if created:
        audit(
            session,
            stack.tenant_id,
            stack.project_id,
            "eval.dataset",
            "eval_dataset",
            row.id,
            {"version": row.version, "cases": row.case_count},
        )
    else:
        response.status_code = status.HTTP_200_OK
    session.commit()
    return evaluation.dataset_out(row) | {"created": created}


@router.post("/datasets/preview")
async def preview_dataset(
    auth: StackEdit, stack_id: str, request: Request, session: SessionDep, format: files.Format = "jsonl"
) -> dict[str, Any]:
    """Parse a file for the review screen without storing it: the cases, or every error by row (ADR-0030)."""
    get_stack(session, auth.tenant, stack_id)
    try:
        cases, errors = files.parse(await _body_bytes(request), format)
    except RuntimeError as exc:
        raise ProblemError(503, "Excel import unavailable", str(exc)) from None
    return {
        "items": [c.model_dump(mode="json", exclude_defaults=True) for c in cases],
        "lineErrors": [e.model_dump() for e in errors[:200]],
        "rowsAre": "spreadsheet rows (header = 1)" if format in ("csv", "xlsx") else ("items" if format == "json" else "lines"),
    }


@router.get("/golden-set/suggestion")
def golden_suggestion(
    auth: StackEdit, stack_id: str, session: SessionDep, documentId: Annotated[list[str] | None, Query()] = None
) -> dict[str, Any]:
    """The suggested size for the selected documents, with its reason. No model call."""
    stack = get_stack(session, auth.tenant, stack_id)
    docs = golden_api.documents(session, stack, documentId or [])
    return golden_api.suggestion(docs) | {
        "documents": [{"id": d.id, "filename": d.filename, "private": "*" not in d.acl} for d in docs],
        "tools": golden_api.allowed_tools(stack),  # their descriptions are sent with the passages
    }


class GoldenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(default="", max_length=4000)  # default: the stack's description
    documentIds: list[str] = Field(default_factory=list, max_length=golden_api.MAX_DOCUMENTS)
    planner: PlannerIn
    consent: bool = False  # required when passages or the description would leave this installation
    answerable: int | None = Field(default=None, ge=0, le=golden.MAX_ANSWERABLE)
    accessDenied: int | None = Field(default=None, ge=0, le=golden.MAX_ACCESS_DENIED)
    negative: int | None = Field(default=None, ge=0, le=golden.MAX_NEGATIVE)


@router.post("/golden-set")
async def golden_set(
    auth: StackEdit, stack_id: str, body: GoldenIn, session: SessionDep, settings: SettingsDep, registry: RegistryDep, deps: RuntimeDep
) -> dict[str, Any]:
    """Generate golden-set cases for review (ADR-0030). Nothing is stored; the response says what was sent where."""
    stack = get_stack(session, auth.tenant, stack_id)
    docs = golden_api.documents(session, stack, body.documentIds)
    s = golden_api.suggestion(docs)
    size = golden.Size(
        body.answerable if body.answerable is not None else s["answerable"],
        body.accessDenied if body.accessDenied is not None else s["accessDenied"],
        body.negative if body.negative is not None else s["negative"],
        s["reason"] if body.answerable is None and body.accessDenied is None and body.negative is None else "set by the user",
    )
    if size.answerable + size.access_denied + size.negative == 0:
        raise ProblemError(422, "Nothing to generate", "Ask for at least one case.")
    description = body.description.strip() or str((stack.draft.get("metadata") or {}).get("description") or "")
    tool_list, tools_source = await golden_api.tools(session, deps, stack)
    what = f"The description and passages of {len(docs)} selected document(s)" if docs else "The description"
    if tool_list:
        what += f" and the names and descriptions of {len(tool_list)} tool(s)"
    provider, model, sent = planner_access(body.planner, body.consent, what, settings, registry, session, deps)
    if provider is None or not model:
        raise ProblemError(409, "Planner unavailable", str(sent.get("unavailable") or "choose a planner model"))
    found = golden_api.passages(session, docs, golden_api.per_document(size, len(docs)))
    out = await golden_api.generate(
        provider, str(sent["kind"]), model, deps, stack, description, docs, found, size, tool_list, tools_source
    )
    audit(
        session,
        stack.tenant_id,
        stack.project_id,
        "eval.golden_set",
        "stack",
        stack.id,
        {"cases": len(out["cases"]), "documents": len(out["documentsSent"]), "provider": sent["provider"], "egress": sent["egress"]},
    )
    session.commit()
    return out | {
        "dataSent": {"to": sent["provider"], "egress": sent["egress"], "documents": out["documentsSent"], "tools": out["toolsSent"]}
    }


@router.get("/datasets")
def list_datasets(auth: StackRead, stack_id: str, session: SessionDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    rows = session.scalars(
        select(EvalDataset).where(EvalDataset.stack_id == stack.id).order_by(EvalDataset.name, EvalDataset.version.desc())
    ).all()
    return {"items": [evaluation.dataset_out(r) for r in rows]}


@router.get("/datasets/{dataset_id}", response_model=None)
def get_dataset(
    auth: StackRead,
    stack_id: str,
    dataset_id: str,
    session: SessionDep,
    format: Literal["view", "json", "jsonl", "csv", "xlsx"] = "view",
) -> dict[str, Any] | Response:
    """`view` (default) for the studio; `json`, `jsonl`, `csv` or `xlsx` downloads the file (ADR-0030)."""
    stack = get_stack(session, auth.tenant, stack_id)
    row = evaluation.get_dataset(session, stack, dataset_id)
    cases = evaluation.dataset_cases(row)
    if format != "view":
        filename = f"{row.name.replace(' ', '_')}-v{row.version}.{format}"
        return Response(
            files.export(cases, format), media_type=MEDIA[format], headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    return evaluation.dataset_out(row) | {"items": [c.model_dump(mode="json", exclude_defaults=True) for c in cases]}


class DatasetStatusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "inactive"]
    reason: str | None = Field(default=None, max_length=300)


@router.patch("/datasets/{dataset_id}")
def set_dataset_status(auth: ProjectManage, stack_id: str, dataset_id: str, body: DatasetStatusIn, session: SessionDep) -> dict[str, Any]:
    """Set a golden-set version aside, or bring it back (ADR-0048). Nothing is deleted. An inactive version is not
    evaluated and is never release evidence, so this is for project admins, like the release policy (ADR-0046)."""
    stack = get_stack(session, auth.tenant, stack_id)
    row = evaluation.get_dataset(session, stack, dataset_id)
    if row.status != body.status:
        row.status = body.status
        detail = {"name": row.name, "version": row.version, "status": body.status, "reason": (body.reason or "").strip() or None}
        audit(session, stack.tenant_id, stack.project_id, "eval.dataset.status", "eval_dataset", row.id, detail)
        session.commit()
    return evaluation.dataset_out(row)


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def start_run(
    auth: StackEdit, idem: Idempotent, stack_id: str, body: RunConfig, session: SessionDep, registry: RegistryDep
) -> dict[str, Any]:
    """Queue an evaluation. Every target is checked first (saved, compiles, same project, environment toolkits exist)."""
    stack = get_stack(session, auth.tenant, stack_id)
    run = evaluation.start_run(session, stack, registry, body)
    knowledge.enqueue(session, stack.tenant_id, "eval", {"runId": run.id}, f"eval:{run.id}:{uuid.uuid4().hex}")
    audit(
        session,
        stack.tenant_id,
        stack.project_id,
        "eval.run",
        "eval_run",
        run.id,
        {"targets": [t["label"] for t in run.config["targets"]], "total": run.total},
    )
    session.commit()
    return evaluation.run_out(run, session.get(EvalDataset, run.dataset_id))


@router.get("/runs")
def list_runs(auth: StackRead, stack_id: str, session: SessionDep, limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    rows = session.scalars(select(EvalRun).where(EvalRun.stack_id == stack.id).order_by(EvalRun.created_at.desc()).limit(limit)).all()
    datasets = {d.id: d for d in session.scalars(select(EvalDataset).where(EvalDataset.id.in_({r.dataset_id for r in rows})))}
    return {"items": [evaluation.run_out(r, datasets.get(r.dataset_id)) for r in rows]}


@router.get("/runs/{run_id}")
def get_run(auth: StackRead, stack_id: str, run_id: str, session: SessionDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    return evaluation.run_out(run, session.get(EvalDataset, run.dataset_id)) | {"report": evaluation.report(session, run)}


@router.get("/runs/{run_id}/transcripts")
def run_transcripts(
    auth: StackEdit,
    stack_id: str,
    run_id: str,
    session: SessionDep,
    deps: RuntimeDep,
    case_id: Annotated[str | None, Query(alias="caseId", max_length=80)] = None,
    target: Annotated[str | None, Query(max_length=40)] = None,
) -> dict[str, Any]:
    """The answers kept for this run (ADR-0050): only where the project opted in before it started, redacted, until
    they expire. Editors and admins only; every read is audited."""
    stack = get_stack(session, auth.tenant, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    setting = (run.config or {}).get("transcripts")
    if not setting:
        return {"kept": False, "reason": "The project did not keep evaluation answers when this run started.", "items": []}
    if deps.cipher is None:
        return {"kept": False, "reason": "No secrets master key: kept answers cannot be opened.", "items": []}
    items = transcripts.read(session, deps.cipher, run, case_id, target)
    what = {"caseId": case_id, "target": target, "turns": len(items)}
    audit(session, auth.tenant, stack.project_id, "eval.transcript.read", "eval_run", run.id, what)
    session.commit()
    reason = None if items else "Nothing kept for this selection, or it expired."
    return {"kept": True, "keepDays": setting.get("keepDays"), "reason": reason, "items": items}


@router.get("/runs/{run_id}/feedback")
def run_feedback(auth: StackRead, stack_id: str, run_id: str, session: SessionDep) -> dict[str, Any]:
    """People's votes on this run's answers, and how often they agree with the checks and the judge (ADR-0061)."""
    stack = get_stack(session, auth.tenant, stack_id)
    return feedback.summary(session, evaluation.get_run(session, stack, run_id), auth.user_id)


@router.put("/runs/{run_id}/feedback")
def vote_on_answer(
    auth: StackEdit, stack_id: str, run_id: str, body: feedback.VoteIn, session: SessionDep, deps: RuntimeDep
) -> dict[str, Any]:
    """Set, change or withdraw the caller's vote on one turn. Earlier votes are kept; the gate never reads votes."""
    stack = get_stack(session, auth.tenant, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    if feedback.vote(session, deps.cipher, run, auth.user_id, body):
        audit(session, auth.tenant, stack.project_id, "eval.feedback", "eval_run", run.id, body.model_dump(mode="json"))
        session.commit()
    return feedback.summary(session, run, auth.user_id)


@router.post("/runs/{run_id}/cancel")
def cancel_run(auth: StackEdit, stack_id: str, run_id: str, session: SessionDep) -> dict[str, Any]:
    """Stops before the next case; results already recorded are kept."""
    stack = get_stack(session, auth.tenant, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    if run.status == "queued":
        run.status = "cancelled"
    elif run.status == "running":
        run.status = "cancelling"
    session.commit()
    return evaluation.run_out(run)


@router.get("/runs/{run_id}/gate", response_model=None)
def run_gate(
    auth: StackRead,
    stack_id: str,
    run_id: str,
    session: SessionDep,
    format: Literal["json", "junit"] = "json",
) -> dict[str, Any] | Response:
    """pass | fail | insufficient. Insufficient until the run has finished: missing evidence never passes."""
    stack = get_stack(session, auth.tenant, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    rep = evaluation.report(session, run)
    if format == "junit":
        labels = [t["label"] for t in run.config["targets"]]
        xml = junit(f"iakare eval {run.id}", labels, rep["results"], rep["gate"])
        return Response(xml, media_type="application/xml")
    out: dict[str, Any] = {"runId": run.id, "runStatus": run.status} | rep["gate"]
    return out


@router.get("/online")
def online(
    auth: StackRead,
    stack_id: str,
    session: SessionDep,
    revision: Annotated[int | None, Query(ge=1)] = None,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> dict[str, Any]:
    """Online figures of real requests (ADR-0021): measured on every run, and judged scores of the sampled ones."""
    stack = get_stack(session, auth.tenant, stack_id)
    votes = feedback.online_votes(session, stack, days, revision)  # ADR-0062
    return scoring.online_summary(session, stack, revision, days) | {"votes": votes}
