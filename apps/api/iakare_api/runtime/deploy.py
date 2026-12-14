"""Plan, approve, apply and verify a local release (ADR-0028).

The plan itself is `iakare_core.deploy` (pure). Here: gathering its inputs from the saved version and the observed
state, the approval bound to the hash, and the apply with real probes. The only change ever made is which saved
version is the release of the environment; external systems are checked, never created or deleted.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.config import Settings
from iakare_api.errors import ProblemError
from iakare_api.models import DeploymentOperation, DeploymentPlan, EvalDataset, EvalRun, Project, Release, Stack, utcnow
from iakare_api.runtime import evaluation, knowledge, serving
from iakare_api.runtime.deps import RuntimeDeps
from iakare_api.runtime.secret_store import make_lookup, stored_refs
from iakare_core import deploy
from iakare_core.composition.flatten import flatten
from iakare_core.evaluation.report import summarize
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import PlanNode, ServingPlan
from iakare_runtime.factory import embedding_kind, model_kind
from iakare_runtime.tools.mcp_toolkit import select as select_tools

log = logging.getLogger("iakare.deploy")
ENV = "local"
ACTIVE = ("applying", "verifying")
HOSTED = {"gemini": "Google Gemini API", "openai": "OpenAI API", "anthropic": "Anthropic API"}


def release_of(session: Session, stack: Stack, environment: str = ENV) -> Release | None:
    return session.scalar(select(Release).where(Release.stack_id == stack.id, Release.environment == environment))


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _model_dep(kind: str, node: PlanNode, target: str) -> deploy.Dependency:
    detail: dict[str, Any] = {"provider": kind, "modelId": node.config.get("modelId") or None}
    if node.config.get("baseUrl"):
        detail["baseUrl"] = node.config["baseUrl"]
    return deploy.Dependency(target, node.qid, node.component, detail, tuple(sorted(set(node.credential_refs.values()))))  # type: ignore[arg-type]


def dependencies(plan: ServingPlan) -> list[deploy.Dependency]:
    deps = [_model_dep(model_kind(m.component), m, "model") for m in (plan.model, *plan.fallbacks)]
    if plan.embedder is not None:
        deps.append(_model_dep(embedding_kind(plan.embedder.config), plan.embedder, "embedding"))
    if plan.vector is not None:
        deps.append(deploy.Dependency("vector_index", plan.vector.qid, plan.vector.component, {"store": "qdrant (operator's)"}))
    if (rr := plan.reranker) is not None:
        detail = {"baseUrl": rr.config.get("baseUrl"), "modelId": rr.config.get("modelId")}
        deps.append(deploy.Dependency("reranker", rr.qid, rr.component, detail, tuple(sorted(set(rr.credential_refs.values())))))
    for t in plan.toolkits:
        c = t.config
        detail = {
            "baseUrl": c.get("baseUrl"),
            "allowedTools": sorted(c.get("allowedTools") or []),
            "confirmTools": sorted(c.get("confirmTools") or []),
            "toolSchemaHashes": dict(sorted((c.get("toolSchemaHashes") or {}).items())),
        }
        deps.append(deploy.Dependency("toolkit", t.qid, t.component, detail, tuple(sorted(set(t.credential_refs.values())))))
    return deps


def release_policy(session: Session, stack: Stack) -> deploy.ReleasePolicy | None:
    project = session.get(Project, stack.project_id)
    raw = project.release_policy if project is not None else None
    return deploy.ReleasePolicy.model_validate(raw) if raw else None


def evidence(session: Session, stack: Stack, revision: int, policy: deploy.ReleasePolicy) -> tuple[deploy.Evidence | None, tuple[str, ...]]:
    """The version's latest qualifying evaluation (ADR-0046), or why none qualifies.

    Qualifying: finished; on the latest active version of one of the design's datasets (the one the policy names, if any);
    that version has no unreviewed AI-generated case, unless the policy allows them; every case ran (no tag filter);
    and this design's version is one of its targets. Older dataset versions do not count: a new version of the golden
    set asks for a new evaluation."""
    rows = session.scalars(
        select(EvalDataset)
        .where(EvalDataset.stack_id == stack.id, EvalDataset.status == "active")  # ADR-0048: inactive versions never count
        .order_by(EvalDataset.name, EvalDataset.version.desc())
    ).all()
    latest: dict[str, EvalDataset] = {}
    for row in rows:
        latest.setdefault(row.name, row)
    wanted = policy.datasets.get(stack.id)
    if wanted is not None:
        latest = {wanted: latest[wanted]} if wanted in latest else {}
        if not latest:
            return None, (f"the policy names dataset {wanted!r}, which this design does not have",)
    if not latest:
        return None, ("this design has no evaluation dataset",)
    notes: list[str] = []
    usable: dict[str, EvalDataset] = {}
    unreviewed_of: dict[str, int] = {}
    for name, row in sorted(latest.items()):
        unreviewed = evaluation.dataset_out(row)["unreviewedGenerated"]
        if unreviewed and policy.requireReviewedDataset:
            notes.append(f"dataset {name} v{row.version} has {unreviewed} AI-generated case(s) not reviewed")
        else:
            usable[row.id] = row
            unreviewed_of[row.id] = unreviewed
    if not usable:
        return None, tuple(notes)
    runs = session.scalars(
        select(EvalRun)
        .where(EvalRun.stack_id == stack.id, EvalRun.status == "succeeded", EvalRun.dataset_id.in_(list(usable)))
        .order_by(EvalRun.finished_at.desc(), EvalRun.created_at.desc())
    ).all()
    for run in runs:
        if run.config.get("tags"):
            continue  # a subset of the cases
        target = next((t for t in run.config["targets"] if t.get("stackId") == stack.id and t.get("revision") == revision), None)
        if target is None:
            continue
        dataset = usable[run.dataset_id]
        results = [r for r in evaluation.results_of(session, run) if r["target"] == target["label"]]
        return (
            deploy.Evidence(
                run_id=run.id,
                dataset_id=dataset.id,
                dataset_name=dataset.name,
                dataset_version=dataset.version,
                dataset_hash=dataset.content_hash,
                target=target["label"],
                evaluated_at=_aware(run.finished_at or run.created_at),
                summary=summarize(results, int(run.config["repetitions"])),
                unreviewed_cases=unreviewed_of[dataset.id],
            ),
            (),
        )
    names = ", ".join(f"{r.name} v{r.version}" for r in usable.values())
    return None, (*notes, f"no finished evaluation of v{revision} on every case of {names}")


def plan_input(
    session: Session,
    stack: Stack,
    registry: Registry,
    settings: Settings,
    revision: int | None,
    override: deploy.GateOverride | None = None,
) -> deploy.PlanInput:
    row, plan = serving.preflight(session, stack, registry, revision, default="latest")
    deps = dependencies(plan)
    refs = {r for d in deps for r in d.credential_refs}
    spec = knowledge.revision_spec(row)
    manifests = {}
    for fn in flatten(spec).nodes.values():
        m = registry.get(fn.node.componentRef)
        manifests[fn.node.componentRef] = m.model_dump(mode="json") if m is not None else None
    sent: set[str] = set()
    for d in deps:
        if d.kind in ("model", "embedding"):
            provider = str(d.detail.get("provider"))
            sent.add(HOSTED.get(provider, f"custom endpoint {d.detail.get('baseUrl') or provider}"))
        elif d.kind == "reranker":  # it receives the question and the candidate passages (ADR-0038)
            sent.add(f"reranker endpoint {d.detail.get('baseUrl')}")
    agent = plan.agent.config
    limits = {k: agent[k] for k in ("deadlineMs", "maxSteps", "maxToolCalls", "maxCostUsd") if agent.get(k) is not None}
    if plan.eval_budget_usd is not None:
        limits["maxDailyEvaluationCostUsd"] = plan.eval_budget_usd
    current = release_of(session, stack)
    policy = release_policy(session, stack)
    found, notes = evidence(session, stack, row.revision, policy) if policy else (None, ())
    return deploy.PlanInput(
        stack_id=stack.id,
        environment=ENV,
        revision=row.revision,
        revision_hash=row.semantic_hash,
        registry_snapshot=deploy.registry_snapshot(manifests),
        current_release=current.revision if current else None,
        credentials_set=frozenset(stored_refs(session, stack.tenant_id, refs)),
        dependencies=tuple(deps),
        data_sent_to=tuple(sorted(sent)),
        write_tools=tuple(sorted(f"{d.node}.{t}" for d in deps if d.kind == "toolkit" for t in d.detail["confirmTools"])),
        limits=limits,
        trace_export=bool(settings.otel_endpoint),
        release_policy=policy,
        evidence=found,
        evidence_notes=notes,
        override=override,
        now=utcnow(),
    )


def create_plan(
    session: Session,
    stack: Stack,
    registry: Registry,
    settings: Settings,
    revision: int | None,
    actor: str,
    override: deploy.GateOverride | None = None,
) -> DeploymentPlan:
    body = deploy.build(plan_input(session, stack, registry, settings, revision, override))
    row = DeploymentPlan(
        tenant_id=stack.tenant_id,
        stack_id=stack.id,
        environment=ENV,
        revision=body["revision"],
        hash=body["hash"],
        body=body,
        status="planned",
        created_by=actor,
    )
    session.add(row)
    session.commit()
    return row


def get_plan(session: Session, stack: Stack, plan_id: str) -> DeploymentPlan:
    row = session.get(DeploymentPlan, plan_id)
    if row is None or row.stack_id != stack.id:
        raise ProblemError(404, "Plan not found")
    return row


def _still_valid(session: Session, stack: Stack, registry: Registry, settings: Settings, row: DeploymentPlan) -> None:
    """Recompute the plan from the current state: a different hash invalidates it (ADR-0028)."""
    if row.status in ("invalidated", "expired", "applied", "failed"):
        raise ProblemError(409, f"Plan {row.status}", row.reason or f"this plan is {row.status}; create a new plan")
    if row.expires_at is not None and _aware(row.expires_at) < utcnow():
        row.status, row.reason = "expired", "the approval expired; plan and approve again"
        session.commit()
        raise ProblemError(409, "Approval expired", row.reason)
    try:
        now = deploy.build(plan_input(session, stack, registry, settings, row.revision, _override_of(row)))
    except ProblemError as exc:
        now = {"hash": None, "revision": row.revision}
        reasons = [f"the version can no longer be planned: {exc.detail}"]
    else:
        reasons = deploy.changes(row.body, now)
    if reasons:
        row.status, row.reason = "invalidated", ("; ".join(reasons))[:500]
        session.commit()
        raise ProblemError(409, "Plan invalidated", row.reason, extra={"reasons": reasons})


def _override_of(row: DeploymentPlan) -> deploy.GateOverride | None:
    """A plan made with a gate override is recomputed with the same override: it is part of what was approved."""
    raw = (row.body.get("quality") or {}).get("override")
    return deploy.GateOverride(by=raw["by"], reason=raw["reason"]) if raw else None


def approve(
    session: Session, stack: Stack, registry: Registry, settings: Settings, plan_id: str, plan_hash: str, actor: str
) -> DeploymentPlan:
    row = get_plan(session, stack, plan_id)
    if plan_hash != row.hash:
        raise ProblemError(409, "Hash mismatch", "the approval must name the hash of this plan exactly, as shown")
    if row.status == "approved":
        return row
    _still_valid(session, stack, registry, settings, row)
    if row.body.get("blockers"):
        raise ProblemError(409, "Plan has blockers", "; ".join(row.body["blockers"])[:500])
    if settings.require_second_approver and actor == row.created_by:
        raise ProblemError(403, "Second approver required", "This installation needs someone other than the plan's author to approve.")
    row.status, row.approved_by, row.approved_at = "approved", actor, utcnow()
    row.expires_at = row.approved_at + timedelta(seconds=deploy.APPROVAL_TTL_S)
    session.commit()
    log.info("plan approved stack=%s plan=%s revision=%d hash=%s by=%s", stack.id, row.id, row.revision, row.hash, actor)
    return row


def _nodes(session: Session, stack: Stack, registry: Registry, revision: int) -> dict[str, PlanNode]:
    _, plan = serving.preflight(session, stack, registry, revision)
    nodes = [plan.model, *plan.fallbacks, *plan.toolkits] + [n for n in (plan.embedder, plan.vector, plan.reranker) if n is not None]
    return {n.qid: n for n in nodes}


async def _probe(session: Session, stack: Stack, deps: RuntimeDeps, op: dict[str, Any], nodes: dict[str, PlanNode]) -> dict[str, Any]:
    """One connect_existing check, against the real system. Never sends a question or calls a tool."""
    started = datetime.now(UTC)
    out: dict[str, Any] = {"step": op["step"], "type": op["type"], "node": op["node"], "target": op["target"]}
    missing = [p["ref"] for p in op.get("preconditions", []) if p["check"] == "credential_set" and not p["met"]]
    lookup = make_lookup(session, stack.tenant_id, deps.cipher)
    detail = op["detail"]
    try:
        if missing:
            raise RuntimeFailure(ErrorCode.unauthenticated, f"credential {missing[0]} is not set")
        node = nodes[op["node"]]
        if op["target"] in ("model", "embedding"):
            provider = deps.provider_factory(detail["provider"], node.config, node.credential_refs, lookup)
            listed = {m.id for m in await provider.list_models(timeout_s=15)}
            model = detail.get("modelId")
            if model and listed and model not in listed and f"models/{model}" not in listed:
                out |= {"status": "warning", "detail": f"the provider answered, but does not list {model}"}
            else:
                out |= {"status": "ok", "detail": f"provider answered ({len(listed)} models listed)"}
        elif op["target"] == "reranker":
            info = await deps.reranker_factory(node.config, node.credential_refs, lookup).info(timeout_s=15)
            want = detail.get("modelId")
            if not info["reranker"]:
                out |= {"status": "failed", "detail": f"the endpoint serves {info['modelId']}, which is not a re-ranker"}
            elif want and info["modelId"] != want:
                out |= {"status": "warning", "detail": f"the endpoint answered, but serves {info['modelId']}, not {want}"}
            else:
                out |= {"status": "ok", "detail": f"reranker answered ({info['modelId']})"}
        elif op["target"] == "vector_index":
            healthy = await deps.index.healthy()
            out |= {"status": "ok" if healthy else "failed", "detail": "vector store answered" if healthy else "vector store not reachable"}
        else:
            async with deps.toolkit_factory(node.qid, node.config, node.credential_refs, lookup) as toolkit:
                tools = await toolkit.discover()
            sel = select_tools(tools, node.config)
            blocked = [e for e in sel.excluded if e["tool"] in detail["allowedTools"]]
            if blocked:
                out |= {"status": "failed", "detail": "; ".join(f"{e['tool']}: {e['reason']}" for e in blocked)[:300]}
            else:
                out |= {"status": "ok", "detail": f"{len(sel.offered)} allowed tools offered as pinned"}
    except RuntimeFailure as exc:
        out |= {"status": "failed", "detail": f"{exc.code.value}: {exc.message}"[:300]}
    except Exception as exc:  # a probe never takes the API down; the step records what happened
        log.exception("probe failed stack=%s node=%s", stack.id, op["node"])
        out |= {"status": "failed", "detail": f"internal: {type(exc).__name__}"}
    out["durationMs"] = round((datetime.now(UTC) - started).total_seconds() * 1000, 1)
    return out


async def apply(
    session: Session, stack: Stack, registry: Registry, settings: Settings, deps: RuntimeDeps, plan_id: str, actor: str
) -> DeploymentOperation:
    row = get_plan(session, stack, plan_id)
    existing = session.scalar(select(DeploymentOperation).where(DeploymentOperation.plan_id == row.id))
    if existing is not None:
        return existing  # idempotent: one operation per plan
    if row.status != "approved":
        raise ProblemError(409, "Plan not approved", "approve this exact plan hash first")
    _still_valid(session, stack, registry, settings, row)
    busy = session.scalar(
        select(DeploymentOperation).where(
            DeploymentOperation.stack_id == stack.id,
            DeploymentOperation.environment == row.environment,
            DeploymentOperation.status.in_(ACTIVE),
        )
    )
    if busy is not None:
        raise ProblemError(409, "Another apply is running", f"operation {busy.id} is {busy.status}")
    current = release_of(session, stack, row.environment)
    op_row = DeploymentOperation(
        tenant_id=stack.tenant_id,
        plan_id=row.id,
        stack_id=stack.id,
        environment=row.environment,
        status="applying",
        steps=[],
        before_revision=current.revision if current else None,
        after_revision=row.revision,
        started_by=actor,
    )
    session.add(op_row)
    session.commit()
    nodes = _nodes(session, stack, registry, row.revision)
    steps: list[dict[str, Any]] = []
    for op in row.body["operations"]:
        if op["type"] == "connect_existing":
            steps.append(await _probe(session, stack, deps, op, nodes))
    if any(s["status"] == "failed" for s in steps):
        steps.append(
            {
                "step": _step(row, "configure_local"),
                "type": "configure_local",
                "status": "skipped",
                "detail": "a check failed: the release was not changed",
            }
        )
        return _finish(session, row, op_row, steps, "failed", "a connect_existing check failed")
    if current is None:
        current = Release(
            tenant_id=stack.tenant_id,
            stack_id=stack.id,
            environment=row.environment,
            revision=row.revision,
            plan_id=row.id,
            operation_id=op_row.id,
            status="applied",
        )
        session.add(current)
    else:
        current.revision, current.plan_id, current.operation_id, current.updated_at = row.revision, row.id, op_row.id, utcnow()
    steps.append(
        {
            "step": _step(row, "configure_local"),
            "type": "configure_local",
            "status": "ok",
            "detail": f"v{row.revision} is the release of {row.environment}"
            + (f" (was v{op_row.before_revision})" if op_row.before_revision else ""),
        }
    )
    op_row.status, op_row.steps = "verifying", steps
    session.commit()
    log.info(
        "release switched stack=%s env=%s v%s -> v%d op=%s", stack.id, row.environment, op_row.before_revision, row.revision, op_row.id
    )
    checks = [await _probe(session, stack, deps, op, nodes) for op in row.body["operations"] if op["type"] == "connect_existing"]
    status = "applied" if all(c["status"] == "ok" for c in checks) else "degraded"
    steps.append(
        {
            "step": _step(row, "verify"),
            "type": "verify",
            "status": "ok" if status == "applied" else "warning",
            "checks": checks,
            "smoke": "not run (only on request: it sends one real request)",
        }
    )
    current.status = status
    return _finish(session, row, op_row, steps, status, None)


def _step(plan: DeploymentPlan, kind: str) -> int:
    return int(next(op["step"] for op in plan.body["operations"] if op["type"] == kind))


def _finish(
    session: Session, plan: DeploymentPlan, op_row: DeploymentOperation, steps: list[dict[str, Any]], status: str, reason: str | None
) -> DeploymentOperation:
    op_row.status, op_row.steps, op_row.finished_at = status, steps, utcnow()
    plan.status = "failed" if status == "failed" else "applied"
    plan.reason = reason
    session.commit()
    log.info("apply finished plan=%s op=%s status=%s", plan.id, op_row.id, status)
    return op_row


async def verify(session: Session, stack: Stack, registry: Registry, deps: RuntimeDeps, operation_id: str) -> DeploymentOperation:
    """Repeat the checks of an applied operation whose release is still active; the release status follows."""
    op_row = session.get(DeploymentOperation, operation_id)
    if op_row is None or op_row.stack_id != stack.id:
        raise ProblemError(404, "Operation not found")
    current = release_of(session, stack, op_row.environment)
    if current is None or current.operation_id != op_row.id:
        raise ProblemError(409, "Not the active release", "this operation's version is no longer the release; verify the current one")
    plan = session.get(DeploymentPlan, op_row.plan_id)
    assert plan is not None
    nodes = _nodes(session, stack, registry, op_row.after_revision)
    checks = [await _probe(session, stack, deps, op, nodes) for op in plan.body["operations"] if op["type"] == "connect_existing"]
    status = "applied" if all(c["status"] == "ok" for c in checks) else "degraded"
    op_row.steps = [
        *op_row.steps,
        {
            "step": len(op_row.steps) + 1,
            "type": "verify",
            "status": "ok" if status == "applied" else "warning",
            "checks": checks,
            "at": utcnow().isoformat(),
        },
    ]
    op_row.status = current.status = status
    session.commit()
    return op_row


def plan_out(row: DeploymentPlan) -> dict[str, Any]:
    return {
        "id": row.id,
        "status": row.status,
        "reason": row.reason,
        "hash": row.hash,
        "revision": row.revision,
        "environment": row.environment,
        "createdBy": row.created_by,
        "createdAt": row.created_at.isoformat(),
        "approvedBy": row.approved_by,
        "approvedAt": row.approved_at.isoformat() if row.approved_at else None,
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "plan": row.body,
    }


def operation_out(row: DeploymentOperation) -> dict[str, Any]:
    return {
        "id": row.id,
        "planId": row.plan_id,
        "status": row.status,
        "environment": row.environment,
        "beforeRevision": row.before_revision,
        "afterRevision": row.after_revision,
        "startedBy": row.started_by,
        "startedAt": row.started_at.isoformat(),
        "finishedAt": row.finished_at.isoformat() if row.finished_at else None,
        "steps": row.steps,
        "note": "external effects are never reverted; to go back, plan the previous version",
    }


def release_out(row: Release | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "environment": row.environment,
        "revision": row.revision,
        "status": row.status,
        "operationId": row.operation_id,
        "updatedAt": row.updated_at.isoformat(),
    }
