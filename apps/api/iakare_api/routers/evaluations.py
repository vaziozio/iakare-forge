"""Offline agent evaluation endpoints (ADR-0018): datasets, runs, reports and the gate."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.models import EvalDataset, EvalRun
from iakare_api.runtime import evaluation, knowledge, scoring
from iakare_api.services import audit, get_stack
from iakare_core.evaluation.models import DATASET_NAME, MAX_DATASET_BYTES, dump_jsonl
from iakare_core.evaluation.report import RunConfig, junit
from iakare_core.registry.loader import Registry

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RegistryDep = Annotated[Registry, Depends(get_registry)]

router = APIRouter(prefix="/api/v1/stacks/{stack_id}/eval", tags=["evaluation"])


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
    stack_id: str,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    response: Response,
    name: Annotated[str, Query(min_length=1, max_length=80)],
) -> dict[str, Any]:
    """The body is the JSONL file itself. Validated as a whole: on any error nothing is stored."""
    stack = get_stack(session, settings.tenant_id, stack_id)
    if not DATASET_NAME.match(name):
        raise ProblemError(422, "Invalid dataset name", "Use letters, digits, space, '_', '.' or '-' (up to 80).")
    row, created = evaluation.add_dataset(session, stack, name, await _body_text(request))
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


@router.get("/datasets")
def list_datasets(stack_id: str, session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    stack = get_stack(session, settings.tenant_id, stack_id)
    rows = session.scalars(
        select(EvalDataset).where(EvalDataset.stack_id == stack.id).order_by(EvalDataset.name, EvalDataset.version.desc())
    ).all()
    return {"items": [evaluation.dataset_out(r) for r in rows]}


@router.get("/datasets/{dataset_id}", response_model=None)
def get_dataset(
    stack_id: str,
    dataset_id: str,
    session: SessionDep,
    settings: SettingsDep,
    format: Literal["json", "jsonl"] = "json",
) -> dict[str, Any] | Response:
    stack = get_stack(session, settings.tenant_id, stack_id)
    row = evaluation.get_dataset(session, stack, dataset_id)
    cases = evaluation.dataset_cases(row)
    if format == "jsonl":
        filename = f"{row.name.replace(' ', '_')}-v{row.version}.jsonl"
        return Response(
            dump_jsonl(cases), media_type="application/x-ndjson", headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    return evaluation.dataset_out(row) | {"items": [c.model_dump(mode="json", exclude_defaults=True) for c in cases]}


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def start_run(stack_id: str, body: RunConfig, session: SessionDep, settings: SettingsDep, registry: RegistryDep) -> dict[str, Any]:
    """Queue an evaluation. Every target is checked first (saved, compiles, same project, environment toolkits exist)."""
    stack = get_stack(session, settings.tenant_id, stack_id)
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
def list_runs(stack_id: str, session: SessionDep, settings: SettingsDep, limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    stack = get_stack(session, settings.tenant_id, stack_id)
    rows = session.scalars(select(EvalRun).where(EvalRun.stack_id == stack.id).order_by(EvalRun.created_at.desc()).limit(limit)).all()
    datasets = {d.id: d for d in session.scalars(select(EvalDataset).where(EvalDataset.id.in_({r.dataset_id for r in rows})))}
    return {"items": [evaluation.run_out(r, datasets.get(r.dataset_id)) for r in rows]}


@router.get("/runs/{run_id}")
def get_run(stack_id: str, run_id: str, session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    stack = get_stack(session, settings.tenant_id, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    return evaluation.run_out(run, session.get(EvalDataset, run.dataset_id)) | {"report": evaluation.report(session, run)}


@router.post("/runs/{run_id}/cancel")
def cancel_run(stack_id: str, run_id: str, session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    """Stops before the next case; results already recorded are kept."""
    stack = get_stack(session, settings.tenant_id, stack_id)
    run = evaluation.get_run(session, stack, run_id)
    if run.status == "queued":
        run.status = "cancelled"
    elif run.status == "running":
        run.status = "cancelling"
    session.commit()
    return evaluation.run_out(run)


@router.get("/runs/{run_id}/gate", response_model=None)
def run_gate(
    stack_id: str,
    run_id: str,
    session: SessionDep,
    settings: SettingsDep,
    format: Literal["json", "junit"] = "json",
) -> dict[str, Any] | Response:
    """pass | fail | insufficient. Insufficient until the run has finished: missing evidence never passes."""
    stack = get_stack(session, settings.tenant_id, stack_id)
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
    stack_id: str,
    session: SessionDep,
    settings: SettingsDep,
    revision: Annotated[int | None, Query(ge=1)] = None,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> dict[str, Any]:
    """Online figures of real requests (ADR-0021): measured on every run, and judged scores of the sampled ones."""
    stack = get_stack(session, settings.tenant_id, stack_id)
    return scoring.online_summary(session, stack, revision, days)
