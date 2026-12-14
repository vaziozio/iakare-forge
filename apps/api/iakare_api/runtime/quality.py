"""A project's quality at a glance (ADR-0048): its golden sets with every version, the evaluations run on them, and
which evaluation each release relied on.

Read only, from what is stored: dataset versions (immutable, never deleted), evaluation runs and their results,
deployment plans and the audit log (who saved a version, who started a run, who changed a version's status). Case
contents and per-case results are not repeated here; the screen reads them from the dataset and run routes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.models import AuditEvent, DeploymentPlan, EvalDataset, EvalRun, Project, Release, Stack
from iakare_api.runtime import evaluation

MAX_RUNS = 200  # most recent evaluation runs of the project


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value).isoformat()  # SQLite returns naive UTC


def _audit(session: Session, project: Project, actions: tuple[str, ...]) -> dict[str, list[AuditEvent]]:
    rows = session.scalars(
        select(AuditEvent)
        .where(AuditEvent.tenant_id == project.tenant_id, AuditEvent.project_id == project.id, AuditEvent.action.in_(actions))
        .order_by(AuditEvent.created_at)
    ).all()
    out: dict[str, list[AuditEvent]] = defaultdict(list)
    for row in rows:
        out[row.target_id].append(row)
    return out


def _who(events: list[AuditEvent], action: str) -> dict[str, Any] | None:
    first = next((e for e in events if e.action == action), None)
    return {"by": first.actor, "at": _iso(first.created_at)} if first else None


def _run(run: EvalRun, dataset: EvalDataset | None, session: Session, started: dict[str, Any] | None) -> dict[str, Any]:
    out = evaluation.run_out(run, dataset) | {
        "startedBy": started,
        "createdAt": _iso(run.created_at),
        "startedAt": _iso(run.started_at),
        "finishedAt": _iso(run.finished_at),
        # ADR-0050: whether this run kept its answers (the project's setting when it started)
        "answersKept": (run.config.get("transcripts") or {}).get("keepDays"),
    }
    if run.status not in ("succeeded", "failed", "cancelled"):
        return out | {"gate": None, "perTarget": []}
    rep = evaluation.report(session, run)  # the run's own gate, with the policies it was started with
    per: list[dict[str, Any]] = []
    for t in run.config["targets"]:
        s = rep["targets"].get(t["label"]) or {}
        per_case = s.get("perCase") or {}
        per.append(
            {
                "label": t["label"],
                "stackId": t.get("stackId"),
                "revision": t.get("revision"),
                "cases": s.get("cases"),
                "passedCases": sum(1 for c in per_case.values() if c["passed"] == c["runs"]),
                "passRate": (s.get("passRate") or {}).get("value"),
                "writesWithoutConfirmation": s.get("writesWithoutConfirmation"),
            }
        )
    return out | {"gate": rep["gate"]["status"], "perTarget": per}


def overview(session: Session, project: Project, can_manage: bool) -> dict[str, Any]:
    stacks = session.scalars(select(Stack).where(Stack.project_id == project.id).order_by(Stack.name)).all()
    stack_ids = [s.id for s in stacks]
    names = {s.id: s.name for s in stacks}
    if not stack_ids:
        return {
            "projectId": project.id,
            "policy": project.release_policy,
            "answers": project.eval_transcripts,
            "canManage": can_manage,
            "stacks": [],
            "datasets": [],
            "runs": [],
        }

    events = _audit(session, project, ("eval.dataset", "eval.dataset.status", "eval.run"))
    datasets = session.scalars(
        select(EvalDataset)
        .where(EvalDataset.stack_id.in_(stack_ids))
        .order_by(EvalDataset.stack_id, EvalDataset.name, EvalDataset.version.desc())
    ).all()
    by_id = {d.id: d for d in datasets}
    runs = session.scalars(select(EvalRun).where(EvalRun.stack_id.in_(stack_ids)).order_by(EvalRun.created_at.desc()).limit(MAX_RUNS)).all()
    runs_per_dataset: dict[str, int] = defaultdict(int)
    for r in runs:
        runs_per_dataset[r.dataset_id] += 1

    # Release evidence: the plan each current release was applied from carries the evaluation it relied on.
    releases = session.scalars(select(Release).where(Release.stack_id.in_(stack_ids))).all()
    plans = {p.id: p for p in session.scalars(select(DeploymentPlan).where(DeploymentPlan.id.in_([r.plan_id for r in releases])))}
    evidence_runs: dict[str, list[str]] = defaultdict(list)
    stack_out: dict[str, dict[str, Any]] = {
        s.id: {"id": s.id, "name": s.name, "latestRevision": s.latest_revision, "release": None, "policyDataset": None} for s in stacks
    }
    for rel in releases:
        plan = plans.get(rel.plan_id)
        quality = ((plan.body or {}).get("quality") or {}) if plan else {}
        ev = quality.get("evidence") or None
        stack_out[rel.stack_id]["release"] = {
            "environment": rel.environment,
            "revision": rel.revision,
            "status": rel.status,
            "at": _iso(rel.updated_at),
            "approvedBy": plan.approved_by if plan else None,
            "quality": quality.get("status"),
            "override": quality.get("override"),
            "evidence": ev,
        }
        if ev and ev.get("runId"):
            evidence_runs[ev["runId"]].append(f"{names.get(rel.stack_id, rel.stack_id)} v{rel.revision}")
    for stack_id, name in ((project.release_policy or {}).get("datasets") or {}).items():
        if stack_id in stack_out:
            stack_out[stack_id]["policyDataset"] = name

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for d in datasets:
        ev = events.get(d.id, [])
        status_changes = [
            {"by": e.actor, "at": _iso(e.created_at), "status": (e.detail or {}).get("status"), "reason": (e.detail or {}).get("reason")}
            for e in ev
            if e.action == "eval.dataset.status"
        ]
        groups[(d.stack_id, d.name)].append(
            evaluation.dataset_out(d)
            | {"createdAt": _iso(d.created_at)}
            | {"savedBy": _who(ev, "eval.dataset"), "statusChanges": status_changes, "runs": runs_per_dataset[d.id]}
        )
    dataset_out = [
        {
            "stackId": stack_id,
            "stackName": names[stack_id],
            "name": name,
            "versions": versions,
            # What a new evaluation or a release plan uses: the newest active version (ADR-0046, ADR-0048).
            "currentVersion": next((v["version"] for v in versions if v["status"] == "active"), None),
        }
        for (stack_id, name), versions in sorted(groups.items(), key=lambda kv: (names[kv[0][0]], kv[0][1]))
    ]
    run_out = []
    for r in runs:
        item = _run(r, by_id.get(r.dataset_id), session, _who(events.get(r.id, []), "eval.run"))
        run_out.append(item | {"stackId": r.stack_id, "stackName": names.get(r.stack_id), "evidenceFor": evidence_runs.get(r.id, [])})
    return {
        "projectId": project.id,
        "policy": project.release_policy,
        "answers": project.eval_transcripts,
        "canManage": can_manage,
        "stacks": list(stack_out.values()),
        "datasets": dataset_out,
        "runs": run_out,
    }
