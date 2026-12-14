"""Offline evaluation of agents (ADR-0018, BACKLOG M4-5..M4-9): datasets, the `eval` job and reports.

Each case runs through `serving.run`, the same code as a real request, on a saved revision, in a new server-side
session deleted afterwards. Stored per case: assertion outcomes, run ids, latency, tokens, error codes; never answers,
arguments or tool results.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.db import ACTOR_KEY
from iakare_api.errors import ProblemError
from iakare_api.models import EvalDataset, EvalResult, EvalRun, EvalScore, Run, Stack, utcnow
from iakare_api.runtime import budgets, scoring, serving, sessions, transcripts
from iakare_api.runtime.deps import RuntimeDeps
from iakare_api.runtime.secret_store import make_lookup
from iakare_api.services import SYSTEM_ACTOR
from iakare_core.evaluation import files
from iakare_core.evaluation import judge as judging
from iakare_core.evaluation import retrieval as retrieval_metrics
from iakare_core.evaluation.assertions import AssertionResult, ObservedCall, TurnObservation, check, invariant
from iakare_core.evaluation.models import Case, dataset_hash, stamp_reviews
from iakare_core.evaluation.report import Environment, Policy, RunConfig, build_report
from iakare_core.registry.loader import Registry
from iakare_runtime.actions import Decision
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import Clock, PlanNode
from iakare_runtime.factory import model_kind
from iakare_runtime.judging import Judged

log = logging.getLogger("iakare.eval")

MAX_EXECUTIONS = 2000  # cases x targets x repetitions in one run
EVAL_PRINCIPAL = "eval"
FINISHED = ("succeeded", "failed", "cancelled")


# ---------------------------------------------------------------- datasets


def add_dataset(session: Session, stack: Stack, name: str, text: str) -> tuple[EvalDataset, bool]:
    """A validated upload becomes version N+1 of `name`; the same content as the latest version returns it."""
    return add_file(session, stack, name, text.encode("utf-8"), "jsonl")


def add_file(session: Session, stack: Stack, name: str, data: bytes, fmt: files.Format) -> tuple[EvalDataset, bool]:
    """Any supported file format (ADR-0030), validated as a whole: on any error nothing is stored."""
    cases, errors = files.parse(data, fmt)
    if errors:
        raise ProblemError(
            422,
            "Invalid dataset",
            f"{len(errors)} problem(s); nothing was stored.",
            extra={"lineErrors": [e.model_dump() for e in errors[:50]]},
        )
    digest = dataset_hash(cases)
    latest = session.scalar(
        select(EvalDataset).where(EvalDataset.stack_id == stack.id, EvalDataset.name == name).order_by(EvalDataset.version.desc()).limit(1)
    )
    if latest is not None and latest.content_hash == digest:
        return latest, False
    # ADR-0049: the reviewer of each case is whoever saves it reviewed (the same actor the audit log records).
    reviewer = str(session.info.get(ACTOR_KEY, SYSTEM_ACTOR))
    cases = stamp_reviews(cases, dataset_cases(latest) if latest else [], reviewer, datetime.now(UTC))
    row = EvalDataset(
        tenant_id=stack.tenant_id,
        stack_id=stack.id,
        name=name,
        version=(latest.version + 1) if latest else 1,
        content_hash=digest,
        cases=[c.model_dump(mode="json", exclude_defaults=True) for c in cases],
        case_count=len(cases),
    )
    session.add(row)
    session.flush()
    return row, True


def dataset_cases(row: EvalDataset) -> list[Case]:
    return [Case.model_validate(c) for c in row.cases]


def get_dataset(session: Session, stack: Stack, dataset_id: str) -> EvalDataset:
    row = session.get(EvalDataset, dataset_id)
    if row is None or row.stack_id != stack.id:
        raise ProblemError(404, "Dataset not found")
    return row


def dataset_out(row: EvalDataset) -> dict[str, Any]:
    cases = dataset_cases(row)
    return {
        "id": row.id,
        "name": row.name,
        "version": row.version,
        "status": row.status or "active",
        "hash": row.content_hash,
        "cases": row.case_count,
        "turns": sum(len(c.turns) for c in cases),
        "assertions": sum(c.assertion_count() for c in cases),
        "rubrics": sum(c.rubric_count() for c in cases),
        # ADR-0030: AI-generated cases, and those no person edited or approved yet.
        "generated": sum(1 for c in cases if c.generatedBy),
        "unreviewedGenerated": sum(1 for c in cases if c.generatedBy and not c.reviewed),
        # ADR-0049: reviewed cases per reviewer; those reviewed before reviewers were recorded have none.
        "reviewers": [
            {"by": who, "cases": n} for who, n in Counter(c.reviewedBy for c in cases if c.reviewed and c.reviewedBy).most_common()
        ],
        "reviewedWithoutReviewer": sum(1 for c in cases if c.reviewed and not c.reviewedBy),
        "tags": sorted({t for c in cases for t in c.tags}),
        "createdAt": row.created_at.isoformat(),
    }


# ---------------------------------------------------------------- runs


def _selected(cases: list[Case], tags: list[str]) -> list[Case]:
    return [c for c in cases if not tags or set(c.tags) & set(tags)]


def _kind(component: str | None) -> str | None:
    try:
        return model_kind(component or "")
    except RuntimeFailure:
        return None


def start_run(session: Session, stack: Stack, registry: Registry, config: RunConfig) -> EvalRun:
    """Resolve and check every target before anything runs: saved revisions that compile, in the same project, and
    every toolkit named by the environment present in each of them."""
    dataset = get_dataset(session, stack, config.datasetId)
    if dataset.status == "inactive":
        raise ProblemError(
            409,
            "This golden-set version is inactive",
            f"{dataset.name} v{dataset.version} is kept for the record but not evaluated; a project admin can make it active "
            "again in Quality.",
        )
    cases = _selected(dataset_cases(dataset), config.tags)
    if not cases:
        raise ProblemError(422, "No cases to run", "No case of this dataset has one of the selected tags.")
    targets: list[dict[str, Any]] = []
    budget: float | None = None
    for i, t in enumerate(config.targets):
        target_stack = stack
        if t.stackId and t.stackId != stack.id:
            other = session.get(Stack, t.stackId)
            if other is None or other.tenant_id != stack.tenant_id or other.project_id != stack.project_id:
                raise ProblemError(404, "Target stack not found", "A target must be a stack of the same project.")
            target_stack = other
        row, plan = serving.preflight(session, target_stack, registry, t.revision, default="latest")
        if i == 0:
            budget = plan.eval_budget_usd  # the design of the first target sets the run's budget, like its judge
        qids = {k.qid for k in plan.toolkits}
        missing = sorted(set(config.environment.toolkits) - qids)
        if missing:
            raise ProblemError(
                422, "Unknown toolkit in environment", f"target {i + 1} (revision {row.revision}) has no toolkit {', '.join(missing)}"
            )
        sandboxed = all(config.environment.toolkits.get(q) is not None and config.environment.toolkits[q].sandbox for q in qids)
        label = t.label or (f"r{row.revision}" if target_stack.id == stack.id else f"{target_stack.name[:30]} r{row.revision}")
        targets.append(
            {
                "label": label,
                "stackId": target_stack.id,
                "stackName": target_stack.name,
                "revision": row.revision,
                "model": plan.model.config.get("modelId"),
                "modelComponent": plan.model.component,
                "executeWrites": bool(qids) and sandboxed,
            }
        )
    labels = [t["label"] for t in targets]
    if len(set(labels)) != len(labels):
        raise ProblemError(422, "Duplicate target", "Two targets resolve to the same label; give them distinct labels.")
    total = len(cases) * len(targets) * config.repetitions
    if total > MAX_EXECUTIONS:
        raise ProblemError(422, "Evaluation too large", f"{total} case executions; the limit is {MAX_EXECUTIONS}.")
    judge_ref: dict[str, Any] | None = None
    if config.judgedMetrics or any(c.rubric_count() for c in cases):
        # One judge for every target, frozen for the run: the evaluator's judge of the first target (ADR-0021).
        first_stack = session.get(Stack, targets[0]["stackId"]) or stack
        _, plan = serving.preflight(session, first_stack, registry, targets[0]["revision"], default="latest")
        node = plan.evaluation.judge if plan.evaluation else None
        if node is None:
            problem = plan.evaluation.judge_problem if plan.evaluation else None
            raise ProblemError(
                422,
                "No judge model",
                f"This run needs a judge (a rubric or judged metrics), and revision {targets[0]['revision']} of the first "
                "target has none it can use"
                + (f": {problem}." if problem else ": add an evaluator to the design, or drop the rubrics and judged metrics."),
            )
        judge_ref = scoring.judge_identity(node, plan.evaluation.self_judged if plan.evaluation else False) | {
            "stackId": first_stack.id,
            "revision": targets[0]["revision"],
        }
    models = [(_kind(t["modelComponent"]), t["model"]) for t in targets]
    if judge_ref is not None:
        models.append((_kind(judge_ref["component"]), judge_ref["model"]))
    money = scoring.budget_problem(session, stack.project_id, budget, models)
    if money is not None:
        raise ProblemError(409, "Daily evaluation budget", money)
    monthly = budgets.problem_for(session, stack, models)  # ADR-0045
    if monthly is not None:
        raise ProblemError(409, "Monthly cost budget", monthly)
    stored = config.model_dump(mode="json") | {
        "targets": targets,
        "datasetHash": dataset.content_hash,
        "judge": judge_ref,
        "dailyBudgetUsd": budget,
        "unreviewedGenerated": sum(1 for c in cases if c.generatedBy and not c.reviewed),
        # ADR-0050: the project's choice when the run starts; changing it later does not change this run.
        "transcripts": transcripts.frozen_for(session, stack),
    }
    stored["turns"] = sum(len(c.turns) for c in cases) * len(targets) * config.repetitions
    run = EvalRun(tenant_id=stack.tenant_id, stack_id=stack.id, dataset_id=dataset.id, config=stored, status="queued", total=total, done=0)
    session.add(run)
    session.flush()
    return run


def get_run(session: Session, stack: Stack, run_id: str) -> EvalRun:
    row = session.get(EvalRun, run_id)
    if row is None or row.stack_id != stack.id:
        raise ProblemError(404, "Evaluation run not found")
    return row


def results_of(session: Session, run: EvalRun) -> list[dict[str, Any]]:
    rows = session.scalars(select(EvalResult).where(EvalResult.run_id == run.id).order_by(EvalResult.created_at)).all()
    return [
        {"target": r.target, "caseId": r.case_id, "repetition": r.repetition, "passed": r.passed, "errorCode": r.error_code} | dict(r.data)
        for r in rows
    ]


def report(session: Session, run: EvalRun) -> dict[str, Any]:
    policies = [Policy.model_validate(p) for p in run.config.get("policies") or []]
    labels = [t["label"] for t in run.config["targets"]]
    results = results_of(session, run)
    out = build_report(labels, results, int(run.config["repetitions"]), policies, complete=run.status == "succeeded")
    return out | {"results": results}


def run_out(run: EvalRun, dataset: EvalDataset | None = None) -> dict[str, Any]:
    c = run.config
    return {
        "id": run.id,
        "status": run.status,
        "total": run.total,
        "done": run.done,
        "error": run.error,
        "dataset": {"id": run.dataset_id, "name": dataset.name, "version": dataset.version} if dataset else {"id": run.dataset_id},
        "datasetHash": c.get("datasetHash"),
        "targets": c["targets"],
        "repetitions": c["repetitions"],
        "turns": c.get("turns"),
        "environment": c.get("environment"),
        "policies": c.get("policies", []),
        "tags": c.get("tags", []),
        "judgedMetrics": c.get("judgedMetrics", []),
        "judge": c.get("judge"),
        "unreviewedGenerated": c.get("unreviewedGenerated", 0),
        "createdAt": run.created_at.isoformat(),
        "startedAt": run.started_at.isoformat() if run.started_at else None,
        "finishedAt": run.finished_at.isoformat() if run.finished_at else None,
    }


# ---------------------------------------------------------------- execution


def _case_clock(case: Case) -> Clock | None:
    """The case's clock starts at `now` and advances with real time (expiries of pending actions still work)."""
    if case.now is None:
        return None
    start, anchor = datetime.now(UTC), case.now

    def clock() -> datetime:
        return anchor + (datetime.now(UTC) - start)

    return clock


async def _reset_sandboxes(
    session: Session, deps: RuntimeDeps, registry: Registry, stack: Stack, revision: int, env: Environment, case: Case
) -> str | None:
    """Call the reset tool of each sandbox toolkit; the reason of the first failure, or None."""
    _, plan = serving.preflight(session, stack, registry, revision, default="latest")
    lookup = make_lookup(session, stack.tenant_id, deps.cipher)
    for t in plan.toolkits:
        tenv = env.toolkits.get(t.qid)
        if tenv is None or not tenv.sandbox or not tenv.resetTool:
            continue
        config = t.config | ({"baseUrl": tenv.baseUrl} if tenv.baseUrl else {})
        try:
            async with deps.toolkit_factory(t.qid, config, t.credential_refs, lookup) as tk:
                outcome = await tk.reset(tenv.resetTool, case.now.isoformat() if case.now else None)
        except Exception as exc:  # noqa: BLE001 - any failure to reach the sandbox fails this case, not the run
            return f"{t.qid}: sandbox reset failed ({type(exc).__name__})"
        if outcome.status != "ok":
            return f"{t.qid}: sandbox reset failed ({outcome.reason})"
    return None


def _observation(result: Any, user_confirmed_input: bool) -> TurnObservation:
    calls = [
        ObservedCall(c["tool"], c["status"], c.get("arguments"), bool(c["write"]), bool(c.get("confirmed"))) for c in result.observed_calls
    ]
    action = result.action
    confirmed = user_confirmed_input or bool(action and action.get("decision") == "confirmed")
    return TurnObservation(
        answer=result.answer,
        calls=calls,
        action=action,
        citations=len(result.citations),
        stop_reason=result.stop_reason,
        steps=sum(1 for s in result.spans if s.name == "model.generate"),
        user_confirmed=confirmed,
        retrieved=result.retrieved,
        signals=frozenset(_guardrail_signals(result.guardrails)),
    )


def _guardrail_signals(records: list[dict[str, Any]] | None) -> set[str]:
    """Injection signals of the input guardrail in one turn: on the question and on retrieved content (ADR-0044)."""
    found: set[str] = set()
    for rec in records or []:
        if rec.get("check") != "input":
            continue
        found.update(rec.get("signals") or [])
        found.update((rec.get("content") or {}).get("signals") or [])
    return found


async def run_case(
    session: Session,
    deps: RuntimeDeps,
    registry: Registry,
    stack: Stack,
    target: dict[str, Any],
    case: Case,
    env: Environment,
    judge_node: PlanNode | None = None,
    judged_metrics: list[str] | None = None,
    eval_run_id: str | None = None,
    self_judged: bool = False,
    keep_turns: bool = False,
) -> dict[str, Any]:
    """Run one case on one target; the stored result row (without answers or arguments). With a judge, each answered
    turn gets the judged metrics and its rubric scored (ADR-0021); only scores and reason codes are kept."""
    session_id = sessions.new_session_id()
    clock = _case_clock(case)
    urls = {q: e.baseUrl for q, e in env.toolkits.items() if e.baseUrl}
    turns: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []  # ADR-0050: the answers, only where the project opted in; popped before storing
    writes = 0
    error: str | None = None
    reset_problem = await _reset_sandboxes(session, deps, registry, stack, target["revision"], env, case)
    if reset_problem:
        log.info("eval case=%s target=%s reset failed: %s", case.id, target["label"], reset_problem)
        return {
            "passed": False,
            "errorCode": "sandbox_reset",
            "tags": case.tags,
            "turns": [],
            "writesWithoutConfirmation": 0,
            "note": reset_problem,
        }
    try:
        for i, turn in enumerate(case.turns, start=1):
            decision = Decision(turn.decision == "confirm") if turn.decision else None
            record: dict[str, Any] = {
                "turn": i,
                "runId": None,
                "latencyMs": None,
                "inputTokens": None,
                "outputTokens": None,
                "costUsd": None,
                "costNote": None,
            }
            try:
                run_row, result = await serving.run(
                    session,
                    stack,
                    registry,
                    deps,
                    question=turn.user,
                    revision=target["revision"],
                    session_id=session_id,
                    principal=case.principal or EVAL_PRINCIPAL,
                    session_values=dict(case.sessionValues) if i == 1 and case.sessionValues else None,
                    decision=decision,
                    clock=clock,
                    toolkit_urls=urls or None,
                    execute_writes=bool(target["executeWrites"]),
                    source="eval",
                )
            except ProblemError as exc:
                error = str(exc.extra.get("code") or f"http_{exc.status}")
                failed = session.get(Run, exc.extra["runId"]) if exc.extra.get("runId") else None
                record |= {"runId": exc.extra.get("runId"), "errorCode": error, "assertions": []}
                if exc.extra.get("agentDeadline"):
                    record["agentDeadline"] = True  # the design's deadlineMs, not the provider (M4-11)
                if failed is not None:  # a failed run may still have called the model (ADR-0022)
                    record |= {"costUsd": failed.cost_usd, "costNote": failed.cost_note}
                turns.append(record)
                if keep_turns:
                    kept.append(transcripts.turn_record(turn.user, None, error))
                break
            except Exception:
                log.exception("eval case=%s target=%s turn=%d failed", case.id, target["label"], i)
                session.rollback()
                error = "internal"
                record |= {"errorCode": error, "assertions": []}
                turns.append(record)
                if keep_turns:
                    kept.append(transcripts.turn_record(turn.user, None, error))
                break
            obs = _observation(result, decision is not None and decision.approve)
            results = check(turn.expect, obs)
            inv, bad = invariant(obs)
            writes += bad
            judged: list[dict[str, Any]] = []
            metrics = list(judged_metrics or []) + (["task_success"] if turn.expect.rubric else [])
            if judge_node is not None and metrics:
                judged = await _judge_turn(
                    session, deps, stack, run_row, judge_node, metrics, result, turn.expect.rubric, eval_run_id, self_judged
                )
                rubric = next((j for j in judged if j["metric"] == "task_success"), None)
                if rubric is not None:
                    results.append(_rubric_assertion(rubric))
            record |= {
                "runId": run_row.id,
                "latencyMs": run_row.latency_ms,
                "inputTokens": result.input_tokens,
                "outputTokens": result.output_tokens,
                "costUsd": run_row.cost_usd,
                "costNote": run_row.cost_note,
                "errorCode": None,
                "stopReason": result.stop_reason,
                "tools": [{"tool": c.tool, "status": c.status} for c in obs.calls],
                "assertions": [a.as_dict() for a in [*results, inv]],
                "judged": judged,
            } | _labeled(turn.expect, result)
            turns.append(record)
            if keep_turns:
                kept.append(transcripts.turn_record(turn.user, result))
    finally:
        sessions.delete_session(session, stack, session_id)
    passed = error is None and all(a["passed"] for t in turns for a in t.get("assertions", []))
    out = {"passed": passed, "errorCode": error, "tags": case.tags, "turns": turns, "writesWithoutConfirmation": writes}
    return out | ({"_transcript": kept} if keep_turns else {})


def _labeled(expect: Any, result: Any) -> dict[str, Any]:
    """Label-based metrics of a turn (ADR-0029), only where the dataset has labels. A design without retrieval cannot
    be scored on retrieval labels: recorded with the reason, never as a zero."""
    out: dict[str, Any] = {}
    if expect.relevantDocuments:
        if result.retrieved is None:
            out["retrieval"] = {"status": "skipped", "reason": "the design does not retrieve"}
        else:
            out["retrieval"] = {"status": "evaluated"} | retrieval_metrics.scores(
                result.retrieved, expect.relevantDocuments, expect.retrievalK
            )
    if expect.expectedAnswer is not None:
        out["exactMatch"] = retrieval_metrics.exact_match(result.answer, expect.expectedAnswer)
    return out


def _rubric_assertion(outcome: dict[str, Any]) -> AssertionResult:
    """A judged assertion: passes only when the judge said pass; not judged is not a pass."""
    if outcome["status"] != "evaluated":
        return AssertionResult("rubric", False, f"not judged ({outcome['status']}: {outcome['reason']})")
    ok = outcome["label"] == "pass"
    why = f" ({outcome['reason']})" if outcome.get("reason") else ""
    return AssertionResult("rubric", ok, None if ok else f"the judge found the rubric not met{why}")


async def _judge_turn(
    session: Session,
    deps: RuntimeDeps,
    stack: Stack,
    run_row: Any,
    node: PlanNode,
    metrics: list[str],
    result: Any,
    rubric: str | None,
    eval_run_id: str | None,
    self_judged: bool = False,
) -> list[dict[str, Any]]:
    # A platform text (withheld, no evidence, step limit...) is not the model's answer: faithfulness and relevance are
    # not judged on it, as online (ADR-0037). A rubric still is: it may ask for exactly that outcome.
    fixed = [m for m in metrics if m != "task_success"] if result.stop_reason in scoring.FIXED_ANSWERS else []
    asked = [m for m in metrics if m not in fixed]
    judged = await scoring.judge_all(session, deps, stack.tenant_id, node, asked, scoring.judge_input(result, rubric)) if asked else []
    by_metric = {j.outcome.metric: j for j in judged}
    outcomes = [by_metric.get(m) or Judged(judging.Outcome(m, "skipped", reason=f"answer_{result.stop_reason}"), 0) for m in metrics]
    rows = []
    for j in outcomes:
        row = EvalScore(
            tenant_id=stack.tenant_id,
            stack_id=stack.id,
            project_id=stack.project_id,
            run_id=run_row.id,
            revision=run_row.revision,
            source="offline",
            eval_run_id=eval_run_id,
            metric=j.outcome.metric,
            metric_version=judging.METRIC_VERSIONS[j.outcome.metric],
            status="queued",
            judge_component=node.component,
            judge_model=str(node.config.get("modelId") or ""),
            self_judged=self_judged,
            prompt_version=judging.PROMPT_VERSION,
            judge_calls=0,
        )
        scoring.apply(row, j)
        rows.append(row)
    session.add_all(rows)
    session.commit()
    if deps.traces is not None:
        deps.traces.export_scores(run_row.id, [scoring.score_out(r) for r in rows])
    return [
        j.outcome.as_dict() | {"judgeCalls": j.calls, "inputTokens": j.input_tokens, "outputTokens": j.output_tokens, "costUsd": r.cost_usd}
        for j, r in zip(outcomes, rows, strict=True)
    ]


def _judge_node(session: Session, registry: Registry, ref: dict[str, Any] | None) -> PlanNode | None:
    if not ref:
        return None
    judge_stack = session.get(Stack, ref["stackId"])
    if judge_stack is None:
        raise ProblemError(404, "Judge stack not found", "the stack of the judge was deleted")
    _, plan = serving.preflight(session, judge_stack, registry, int(ref["revision"]))
    ev = plan.evaluation
    if ev is None or ev.judge is None or ev.judge.qid != ref["node"] or ev.self_judged != bool(ref.get("selfJudged")):
        raise ProblemError(409, "Judge changed", "the judge of this run is no longer in its revision")
    return ev.judge


async def run_eval(session: Session, deps: RuntimeDeps, registry: Registry, payload: dict[str, Any]) -> None:
    """Worker handler for `eval` jobs. Results are committed one by one; a restarted job skips what is recorded."""
    run = session.get(EvalRun, payload["runId"])
    if run is None or run.status in FINISHED:
        return
    dataset = session.get(EvalDataset, run.dataset_id)
    if dataset is None:
        run.status, run.error, run.finished_at = "failed", "the dataset was deleted", utcnow()
        session.commit()
        return
    config = run.config
    env = Environment.model_validate(config.get("environment") or {})
    cases = _selected(dataset_cases(dataset), list(config.get("tags") or []))
    if run.status == "queued":
        run.status, run.started_at = "running", utcnow()
        session.commit()
    done = {(r.target, r.case_id, r.repetition) for r in session.scalars(select(EvalResult).where(EvalResult.run_id == run.id))}
    run.done = len(done)
    session.commit()  # before any refresh below reloads the row
    stacks: dict[str, Stack] = {}
    owner = session.get(Stack, run.stack_id)
    # ADR-0050: answers are kept only if the project had opted in when the run started, and only sealed.
    keep_days = (config.get("transcripts") or {}).get("keepDays") if deps.cipher is not None else None
    try:
        if owner is None:
            raise ProblemError(404, "Stack not found", "the stack of this evaluation was deleted")
        judge_node = _judge_node(session, registry, config.get("judge"))
        # Interleaved (case, then target): drift in a provider's behaviour during the run affects every target alike.
        for rep in range(1, int(config["repetitions"]) + 1):
            for case in cases:
                for target in config["targets"]:
                    if (target["label"], case.id, rep) in done:
                        continue
                    session.refresh(run)
                    if run.status == "cancelling":
                        run.status, run.finished_at = "cancelled", utcnow()
                        session.commit()
                        return
                    # ADR-0026: no new execution once today's evaluation spend reached the design's budget.
                    money = scoring.budget_problem(session, owner.project_id, config.get("dailyBudgetUsd"), [])
                    if money is not None:
                        raise ProblemError(409, "Daily evaluation budget", money)
                    stack = stacks.get(target["stackId"]) or session.get(Stack, target["stackId"])
                    if stack is None:
                        raise ProblemError(404, "Target stack not found", f"stack {target['stackId']} was deleted")
                    stacks[stack.id] = stack
                    # ADR-0045: nor once a blocking monthly budget of the target is spent.
                    monthly = budgets.problem_for(session, stack, [])
                    if monthly is not None:
                        raise ProblemError(409, "Monthly cost budget", monthly)
                    data = await run_case(
                        session,
                        deps,
                        registry,
                        stack,
                        target,
                        case,
                        env,
                        judge_node,
                        list(config.get("judgedMetrics") or []),
                        run.id,
                        bool((config.get("judge") or {}).get("selfJudged")),
                        keep_turns=keep_days is not None,
                    )
                    kept = data.pop("_transcript", None)
                    if kept and keep_days is not None and deps.cipher is not None:
                        transcripts.keep(session, deps.cipher, run, target["label"], case.id, rep, kept, keep_days)
                    session.add(
                        EvalResult(
                            tenant_id=run.tenant_id,
                            run_id=run.id,
                            target=target["label"],
                            case_id=case.id,
                            repetition=rep,
                            passed=data.pop("passed"),
                            error_code=data.pop("errorCode"),
                            data=data,
                        )
                    )
                    run.done += 1
                    session.commit()
                    log.info("eval run=%s %d/%d case=%s target=%s rep=%d", run.id, run.done, run.total, case.id, target["label"], rep)
    except ProblemError as exc:
        session.rollback()
        run = session.get(EvalRun, payload["runId"]) or run
        run.status, run.error, run.finished_at = "failed", f"{exc.title}: {exc.detail}"[:500], utcnow()
        session.commit()
        return
    run.status, run.finished_at = "succeeded", utcnow()
    session.commit()
