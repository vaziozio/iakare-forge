"""Judged scores of runs (ADR-0021): online sampling with a bounded in-process queue, and the judge calls shared with
offline evaluation.

The content the judge needs (question, evidence, answer, as the flow handled them) lives only in memory, in the queue,
until it is scored. Rows keep scores, labels, statuses, reason codes and provenance.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from iakare_api.db import Database
from iakare_api.models import EvalScore, Run, Stack, Tenant, utcnow
from iakare_api.runtime import budgets
from iakare_api.runtime.deps import RuntimeDeps
from iakare_api.runtime.secret_store import make_lookup
from iakare_core import pricing
from iakare_core.evaluation import judge
from iakare_runtime import judging
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import EvaluationPlan, InvokeResult, PlanNode
from iakare_runtime.factory import model_kind

log = logging.getLogger("iakare.scoring")

FIXED_ANSWERS = {
    "blocked",
    "withheld",
    "no_evidence",
    "max_steps",
    "action_refused",
    "cost_limit",
}  # platform texts, not the model's answer


def judge_input(result: InvokeResult, rubric: str | None = None) -> judge.JudgeInput:
    actions = tuple(f"called {c['tool']}: {c['status']}" for c in result.tool_calls)
    if result.action:
        actions += (f"action {result.action.get('tool')}: {result.action.get('decision')} -> {result.action.get('status')}",)
    if result.pending_action:
        actions += (f"proposed {result.pending_action.get('tool')} and asked the user to confirm",)
    return judge.JudgeInput(
        question=result.sent_question,
        answer=result.answer,
        evidence=tuple(result.evidence),
        actions=actions,
        rubric=rubric,
        before=result.previous,
    )


def judge_identity(node: PlanNode, self_judged: bool = False) -> dict[str, Any]:
    return {
        "node": node.qid,
        "component": node.component,
        "model": str(node.config.get("modelId") or ""),
        "promptVersion": judge.PROMPT_VERSION,
        "selfJudged": self_judged,  # ADR-0023: the answering model judges itself (no judge set)
    }


async def judge_all(
    session: Session, deps: RuntimeDeps, tenant_id: str, node: PlanNode, metrics: list[str], data: judge.JudgeInput
) -> list[judging.Judged]:
    """Score each metric with the judge node; a provider that cannot be built fails every metric with its code."""
    try:
        kind = model_kind(node.component)
        provider = deps.provider_factory(kind, node.config, node.credential_refs, make_lookup(session, tenant_id, deps.cipher))
    except RuntimeFailure as exc:
        return [judging.Judged(judge.Outcome(m, "failed", reason=exc.code.value), 0) for m in metrics]
    model = str(node.config.get("modelId") or "")
    return [await judging.score(provider, kind, model, m, data) for m in metrics]


def score_out(row: EvalScore) -> dict[str, Any]:
    return {
        "metric": row.metric,
        "metricVersion": row.metric_version,
        "source": row.source,
        "status": row.status,
        "score": row.score,
        "label": row.label,
        "reason": row.reason,
        "judgeComponent": row.judge_component,
        "judgeModel": row.judge_model,
        "selfJudged": row.self_judged,
        "promptVersion": row.prompt_version,
        "inclusionProbability": row.inclusion_probability,
        "evalRunId": row.eval_run_id,
        "judgeCalls": row.judge_calls,
        "inputTokens": row.input_tokens,
        "outputTokens": row.output_tokens,
        "latencyMs": row.latency_ms,
        "costUsd": row.cost_usd,  # judge calls, estimated from the dated price table (ADR-0022)
        "scoredAt": row.scored_at.isoformat() if row.scored_at else None,
    }


def judge_cost(component: str | None, model: str | None, judged: judging.Judged) -> pricing.Estimate:
    """Estimated cost of the judge calls behind one score; no call made costs nothing."""
    if judged.calls == 0:
        return pricing.Estimate(0.0, pricing.table().version, 0)
    try:
        kind: str | None = model_kind(component or "")
    except RuntimeFailure:
        kind = None
    return pricing.call_cost(kind, model, judged.input_tokens, judged.output_tokens)


def apply(row: EvalScore, judged: judging.Judged) -> None:
    o = judged.outcome
    row.status, row.score, row.label, row.reason = o.status, o.score, o.label, o.reason
    row.judge_calls, row.input_tokens, row.output_tokens = judged.calls, judged.input_tokens, judged.output_tokens
    row.latency_ms, row.scored_at = judged.latency_ms, utcnow()
    row.cost_usd = judge_cost(row.judge_component, row.judge_model, judged).usd


def scores_of(session: Session, run_id: str) -> list[dict[str, Any]]:
    rows = session.scalars(select(EvalScore).where(EvalScore.run_id == run_id).order_by(EvalScore.source, EvalScore.metric)).all()
    return [score_out(r) for r in rows]


def _kind_model(node: PlanNode) -> tuple[str | None, str | None]:
    try:
        kind: str | None = model_kind(node.component)
    except RuntimeFailure:
        kind = None
    return kind, (str(node.config.get("modelId") or "") or None)


def evaluation_spend_today(session: Session, project_id: str) -> tuple[float, int]:
    """Estimated evaluation spend today (UTC) in a project (ADR-0026): offline evaluation turns (`source = eval`) and
    judge calls of every score, online and offline. Returns (usd, parts without an estimate)."""
    day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    turns = (
        select(Run.cost_usd)
        .join(Stack, Stack.id == Run.stack_id)
        .where(Stack.project_id == project_id, Run.source == "eval", Run.created_at >= day)
    )
    scores = select(EvalScore.cost_usd).where(EvalScore.project_id == project_id, EvalScore.created_at >= day, EvalScore.judge_calls > 0)
    costs = [*session.scalars(turns), *session.scalars(scores)]
    return sum(c for c in costs if c is not None), sum(1 for c in costs if c is None)


def budget_problem(session: Session, project_id: str, budget: float | None, models: list[tuple[str | None, str | None]]) -> str | None:
    """Why the design's daily evaluation budget does not allow more spend now, or None (ADR-0026): every model that
    would be called must be priced, and today's spend must be under the budget."""
    if budget is None:
        return None
    for kind, model in models:
        if not pricing.has_price(kind, model):
            return f"budget_unverifiable: {kind}/{model} has no price, so maxDailyEvaluationCostUsd cannot be checked"
    spent, missing = evaluation_spend_today(session, project_id)
    if missing:
        return f"budget_unverifiable: {missing} evaluation calls today have no cost estimate"
    if spent >= budget:
        return f"daily_cost_budget: {spent:.4f} USD spent today of {budget:.4f} USD (runtime.maxDailyEvaluationCostUsd)"
    return None


def judge_calls_today(session: Session, project_id: str) -> int:
    """Judge calls used or reserved today (UTC) by online scoring of a project."""
    day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    used = session.scalar(
        select(func.coalesce(func.sum(EvalScore.judge_calls), 0)).where(
            EvalScore.project_id == project_id, EvalScore.source == "online", EvalScore.created_at >= day
        )
    )
    reserved = session.scalar(
        select(func.count()).where(
            EvalScore.project_id == project_id,
            EvalScore.source == "online",
            EvalScore.status == "queued",
            EvalScore.created_at >= day,
        )
    )
    return int(used or 0) + int(reserved or 0)


@dataclass
class _Item:
    run_id: str
    tenant_id: str
    judge_node: PlanNode
    metrics: list[str]
    data: judge.JudgeInput = field(repr=False)


class OnlineScorer:
    """Scores sampled runs after the response, one at a time, from a bounded queue (ADR-0021)."""

    def __init__(self, db: Database, deps: RuntimeDeps) -> None:
        self.db = db
        self.deps = deps
        self.queue: asyncio.Queue[_Item] = asyncio.Queue(maxsize=max(1, deps.settings.online_eval_queue_size))
        self.dropped = 0
        self.processed = 0
        self.retry_delays_s: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0)  # storing a score while the database is busy
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self.recover()
        self._task = asyncio.create_task(self._loop(), name="iakare-online-eval")

    def recover(self) -> int:
        """Scores left queued by a stopped process cannot be scored any more (their content was in memory).
        One transaction per tenant, in that tenant's context (ADR-0032)."""
        with self.db.worker() as s:
            tenants = list(s.scalars(select(Tenant.id)))
        count = 0
        for tenant in tenants:
            with self.db.tenant(tenant) as s:
                stale = s.execute(
                    update(EvalScore)
                    .where(EvalScore.tenant_id == tenant, EvalScore.source == "online", EvalScore.status == "queued")
                    .values(status="failed", reason="interrupted", scored_at=utcnow())
                )
                s.commit()
                count += int(stale.rowcount or 0)  # type: ignore[attr-defined]
        if count:
            log.info("online scores interrupted by a restart: %d", count)
        return count

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def idle(self, timeout_s: float = 30.0) -> None:
        """Wait until the queue is empty and the item in progress is done (tests, shutdown)."""
        await asyncio.wait_for(self.queue.join(), timeout_s)

    def offer(self, session: Session, stack: Stack, run: Run, evaluation: EvaluationPlan, result: InvokeResult) -> str:
        """Decide for a finished run: not sampled, skipped (with the reason recorded) or queued. Returns the decision."""
        if not evaluation.online or evaluation.judge is None:
            return "off"
        included, probability = judge.sampled(run.id, evaluation.sample_rate)
        if not included:
            return "not_sampled"
        metrics = list(evaluation.judged)
        identity = judge_identity(evaluation.judge, evaluation.self_judged)
        reason: str | None = None
        if result.stop_reason in FIXED_ANSWERS:
            reason = f"answer_{result.stop_reason}"
        else:
            cap = self.deps.settings.eval_daily_judge_calls
            money = budget_problem(session, stack.project_id, evaluation.daily_budget_usd, [_kind_model(evaluation.judge)])
            monthly = None if money is not None else budgets.problem_for(session, stack, [_kind_model(evaluation.judge)])
            if money is not None:
                reason = money.split(":", 1)[0]  # daily_cost_budget | budget_unverifiable
            elif monthly is not None:
                reason = monthly.split(":", 1)[0]  # monthly_cost_budget | budget_unverifiable (ADR-0045)
            elif cap > 0 and judge_calls_today(session, stack.project_id) + len(metrics) > cap:
                reason = "budget"
            elif self.queue.full():
                reason = "queue_full"
                self.dropped += 1
        rows = [
            EvalScore(
                tenant_id=stack.tenant_id,
                stack_id=stack.id,
                project_id=stack.project_id,
                run_id=run.id,
                revision=run.revision,
                source="online",
                metric=m,
                metric_version=judge.METRIC_VERSIONS[m],
                status="skipped" if reason else "queued",
                reason=reason,
                judge_component=identity["component"],
                judge_model=identity["model"],
                self_judged=identity["selfJudged"],
                prompt_version=judge.PROMPT_VERSION,
                inclusion_probability=probability,
                judge_calls=0,
                scored_at=utcnow() if reason else None,
            )
            for m in metrics
        ]
        session.add_all(rows)
        try:
            session.commit()
        except IntegrityError:  # already decided for this run: never score twice
            session.rollback()
            return "duplicate"
        if reason:
            self._export(run.id, rows)
            return f"skipped:{reason}"
        self.queue.put_nowait(_Item(run.id, stack.tenant_id, evaluation.judge, metrics, judge_input(result)))
        return "queued"

    async def _loop(self) -> None:
        while True:
            item = await self.queue.get()
            try:
                await self._score(item)
            except Exception:
                log.exception("online scoring failed run=%s", item.run_id)
                self._fail(item, "internal")
            finally:
                self.processed += 1
                self.queue.task_done()

    async def _score(self, item: _Item) -> None:
        with self.db.tenant(item.tenant_id) as s:
            queued = {
                r.metric
                for r in s.scalars(
                    select(EvalScore).where(EvalScore.run_id == item.run_id, EvalScore.source == "online", EvalScore.status == "queued")
                )
            }
            todo = [m for m in item.metrics if m in queued]
            if not todo:
                return
            # The session only reads (the judge's credential); nothing is written while the judge answers.
            outcomes = await judge_all(s, self.deps, item.tenant_id, item.judge_node, todo, item.data)
            s.rollback()
        # A short transaction of its own, retried while another writer (a request, SQLite) holds the database.
        for attempt, delay in enumerate((*self.retry_delays_s, None)):
            try:
                rows = self._store(item.tenant_id, item.run_id, outcomes)
            except OperationalError:
                if delay is None:
                    log.exception("online scores not stored run=%s", item.run_id)
                    self._fail(item, "store_error")
                    return
                log.warning("online scores: database busy run=%s attempt=%d", item.run_id, attempt + 1)
                await asyncio.sleep(delay)
                continue
            self._export(item.run_id, rows)
            log.info(
                "online scores run=%s %s",
                item.run_id,
                " ".join(f"{r.metric}={r.status}:{r.score if r.score is not None else r.reason}" for r in rows),
            )
            return

    def _store(self, tenant: str, run_id: str, outcomes: list[judging.Judged]) -> list[EvalScore]:
        with self.db.tenant(tenant) as s:
            rows = {
                r.metric: r
                for r in s.scalars(
                    select(EvalScore).where(EvalScore.run_id == run_id, EvalScore.source == "online", EvalScore.status == "queued")
                )
            }
            for judged in outcomes:
                if judged.outcome.metric in rows:
                    apply(rows[judged.outcome.metric], judged)
            s.commit()
            return list(rows.values())

    def _fail(self, item: _Item, reason: str) -> None:
        """A score that could not be completed is failed, never left queued (best effort: a restart also recovers)."""
        try:
            with self.db.tenant(item.tenant_id) as s:
                s.execute(
                    update(EvalScore)
                    .where(EvalScore.run_id == item.run_id, EvalScore.source == "online", EvalScore.status == "queued")
                    .values(status="failed", reason=reason, scored_at=utcnow())
                )
                s.commit()
        except Exception:
            log.exception("online scores left queued run=%s (a restart marks them interrupted)", item.run_id)

    def _export(self, run_id: str, rows: list[EvalScore]) -> None:
        if self.deps.traces is not None:
            self.deps.traces.export_scores(run_id, [score_out(r) for r in rows])


def online_summary(session: Session, stack: Stack, revision: int | None, days: int) -> dict[str, Any]:
    """Per revision: runs measured on every run (all of them), and the judged scores of the sampled ones, apart."""
    since = utcnow() - timedelta(days=days)
    run_q = select(Run).where(Run.stack_id == stack.id, Run.created_at >= since, Run.source == "request")
    if revision is not None:
        run_q = run_q.where(Run.revision == revision)
    runs = list(session.scalars(run_q))
    score_q = select(EvalScore).where(EvalScore.stack_id == stack.id, EvalScore.source == "online", EvalScore.created_at >= since)
    if revision is not None:
        score_q = score_q.where(EvalScore.revision == revision)
    scores = list(session.scalars(score_q))
    latencies = sorted(r.latency_ms for r in runs if r.status == "succeeded")
    failed = sum(1 for r in runs if r.status != "succeeded")

    def pct(q: float) -> float | None:
        if not latencies:
            return None
        return round(latencies[max(1, math.ceil(q / 100 * len(latencies))) - 1], 1)

    metrics: dict[str, Any] = {}
    for m in sorted({s.metric for s in scores}):
        rows = [s for s in scores if s.metric == m]
        values = [s.score for s in rows if s.status == "evaluated" and s.score is not None]
        reasons: dict[str, int] = {}
        for s in rows:
            if s.status in ("skipped", "failed"):
                key = f"{s.status}:{s.reason}"
                reasons[key] = reasons.get(key, 0) + 1
        metrics[m] = {
            "sampled": len(rows),
            "evaluated": len(values),
            "queued": sum(1 for s in rows if s.status == "queued"),
            "skipped": sum(1 for s in rows if s.status == "skipped"),
            "failed": sum(1 for s in rows if s.status == "failed"),
            "mean": round(sum(values) / len(values), 4) if values else None,
            "reasons": dict(sorted(reasons.items())),
            "judges": sorted({f"{s.judge_component} {s.judge_model}{' (self-judged)' if s.self_judged else ''}".strip() for s in rows}),
            "promptVersions": sorted({s.prompt_version for s in rows}),
            "inclusionProbability": sorted({s.inclusion_probability for s in rows if s.inclusion_probability is not None}),
        }
    return {
        "window": {"days": days, "since": since.isoformat()},
        "revision": revision,
        "population": "online: real requests on saved versions (evaluation runs excluded); not comparable to offline datasets",
        "runs": {
            "total": len(runs),
            "failed": failed,
            "errorRate": {"value": round(failed / len(runs), 4) if runs else None, "numerator": failed, "denominator": len(runs)},
            "latencyMs": {"p50": pct(50), "p95": pct(95), "runs": len(latencies)},
            "tokens": {
                "input": sum(r.input_tokens or 0 for r in runs),
                "output": sum(r.output_tokens or 0 for r in runs),
                "runsWithoutUsage": sum(1 for r in runs if r.status == "succeeded" and r.input_tokens is None),
            },
            "cost": _cost_sum([r.cost_usd for r in runs], [r.cost_note for r in runs]),
        },
        "judged": metrics,
        "judgeCost": _cost_sum([s.cost_usd for s in scores if s.status != "queued"], None),
    }


_NOT_RECORDED = "no estimate recorded: written before cost estimates (migration 0007) or the model has no price"


def _cost_sum(values: list[float | None], notes: list[str | None] | None) -> dict[str, Any]:
    """Estimated total (ADR-0022), given only when every item has an estimate.

    ``partialUsd`` sums the items that do have one, so a stack with older runs still
    shows what its recent traffic cost; it is never presented as the total.
    """
    notes = notes if notes is not None else [None] * len(values)
    missing = [n for v, n in zip(values, notes, strict=True) if v is None]
    priced = [v for v in values if v is not None]
    total = None if missing or not values else round(sum(priced), 10)
    return {
        "usd": 0.0 if not values else total,
        "meanUsd": round(total / len(values), 10) if total is not None and values else None,
        "partialUsd": round(sum(priced), 10),
        "withEstimate": len(priced),
        "withoutEstimate": len(missing),
        "reason": next((n for n in missing if n), _NOT_RECORDED if missing else None),
        "prices": sorted({n for v, n in zip(values, notes, strict=True) if v is not None and n}),
        "estimated": True,
    }
