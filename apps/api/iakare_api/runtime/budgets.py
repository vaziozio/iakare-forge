"""Monthly cost budgets per tenant, project and design (ADR-0045).

A budget is checked before every run: production requests, evaluation turns and online judging alike.
- `on_reach: block` refuses new work once the month's spend reaches the limit.
- `on_reach: alert` only records alerts.

Spend is the estimated cost of runs of every source plus judge calls (ADR-0022, ADR-0026), counted in the budget's
calendar month in its time zone.

The check runs before a run, and a run's cost is known only after it returns. So the spend can pass the limit by
the runs already in flight when it was reached. The docs say so.

Alerts are recorded once per budget, month and kind:
- a threshold crossed;
- a forecast that the month will end above the limit.

They are evaluated on every check and every read. Delivery to a channel (e-mail, webhook) is not implemented: alerts
are read through the API and the studio.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from iakare_api.errors import ProblemError
from iakare_api.models import BudgetAlert, CostBudget, EvalRun, EvalScore, Project, Run, Stack
from iakare_core import pricing
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.factory import model_kind

log = logging.getLogger("iakare.budgets")

SCOPES = ("tenant", "project", "stack")
DEFAULT_THRESHOLDS = (0.5, 0.8, 1.0)
# A forecast needs some history: before this share of the month has passed, a projection is mostly noise.
MIN_FORECAST_ELAPSED = 0.1
# A model comparison worth suggesting needs this many cases per target.
MIN_COMPARISON_CASES = 20


@dataclass(frozen=True)
class Period:
    start: datetime  # UTC
    end: datetime  # UTC, exclusive
    label: str  # YYYY-MM in the budget's time zone
    elapsed: float  # share of the month gone, 0..1

    @staticmethod
    def of(timezone: str, now: datetime | None = None) -> Period:
        tz = ZoneInfo(timezone)
        local = (now or datetime.now(UTC)).astimezone(tz)
        start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        nxt = (start + timedelta(days=32)).replace(day=1)
        total = (nxt - start).total_seconds()
        return Period(
            start.astimezone(UTC), nxt.astimezone(UTC), start.strftime("%Y-%m"), min(1.0, (local - start).total_seconds() / total)
        )


@dataclass(frozen=True)
class Status:
    budget: CostBudget
    period: Period
    spent_usd: float
    without_estimate: int  # runs and judge calls with no cost estimate this month
    projected_usd: float | None  # month-end spend at the current rate; None too early in the month

    @property
    def reached(self) -> bool:
        return self.spent_usd >= self.budget.monthly_usd

    def exhausts_on(self) -> str | None:
        """The day (budget's time zone) the limit is reached at the current rate, if this month."""
        if self.projected_usd is None or self.projected_usd <= self.budget.monthly_usd or self.spent_usd <= 0:
            return None
        month = (self.period.end - self.period.start).total_seconds()
        rate = self.spent_usd / (self.period.elapsed * month)  # USD per second
        at = self.period.start + timedelta(seconds=self.budget.monthly_usd / rate)
        return at.astimezone(ZoneInfo(self.budget.timezone)).date().isoformat() if at < self.period.end else None

    def out(self) -> dict[str, Any]:
        b = self.budget
        return {
            "id": b.id,
            "scope": b.scope,
            "scopeId": b.scope_id,
            "monthlyUsd": b.monthly_usd,
            "onReach": b.on_reach,
            "thresholds": list(b.thresholds),
            "timezone": b.timezone,
            "period": self.period.label,
            "spentUsd": round(self.spent_usd, 6),
            "usedFraction": round(self.spent_usd / b.monthly_usd, 4) if b.monthly_usd > 0 else (1.0 if self.spent_usd > 0 else 0.0),
            "withoutEstimate": self.without_estimate,
            "projectedUsd": None if self.projected_usd is None else round(self.projected_usd, 6),
            "exhaustsOn": self.exhausts_on(),
            "reached": self.reached,
            "estimated": True,  # from the dated price table (ADR-0022); never a provider invoice
            "updatedBy": b.updated_by,
            "updatedAt": b.updated_at.isoformat() if b.updated_at else None,
        }


# ---------------------------------------------------------------- spend


def _run_query(budget: CostBudget, period: Period) -> Select[Any]:
    q = select(Run).where(Run.tenant_id == budget.tenant_id, Run.created_at >= period.start, Run.created_at < period.end)
    if budget.scope == "project":
        q = q.join(Stack, Stack.id == Run.stack_id).where(Stack.project_id == budget.scope_id)
    elif budget.scope == "stack":
        q = q.where(Run.stack_id == budget.scope_id)
    return q


def _score_query(budget: CostBudget, period: Period) -> Select[Any]:
    q = select(EvalScore).where(
        EvalScore.tenant_id == budget.tenant_id,
        EvalScore.created_at >= period.start,
        EvalScore.created_at < period.end,
        EvalScore.judge_calls > 0,
    )
    if budget.scope == "project":
        q = q.where(EvalScore.project_id == budget.scope_id)
    elif budget.scope == "stack":
        q = q.where(EvalScore.stack_id == budget.scope_id)
    return q


def status_of(session: Session, budget: CostBudget, now: datetime | None = None) -> Status:
    period = Period.of(budget.timezone, now)
    runs = session.scalars(_run_query(budget, period).with_only_columns(Run.cost_usd)).all()
    scores = session.scalars(_score_query(budget, period).with_only_columns(EvalScore.cost_usd)).all()
    costs = [*runs, *scores]
    spent = sum(c for c in costs if c is not None)
    missing = sum(1 for c in costs if c is None)
    projected = spent / period.elapsed if period.elapsed >= MIN_FORECAST_ELAPSED else None
    return Status(budget, period, spent, missing, projected)


# ---------------------------------------------------------------- hierarchy


def chain_for(session: Session, tenant: str, project_id: str, stack_id: str) -> list[CostBudget]:
    """The budgets that apply to one design: its own, its project's and its tenant's (innermost first)."""
    rows = session.scalars(
        select(CostBudget).where(
            CostBudget.tenant_id == tenant,
            ((CostBudget.scope == "stack") & (CostBudget.scope_id == stack_id))
            | ((CostBudget.scope == "project") & (CostBudget.scope_id == project_id))
            | ((CostBudget.scope == "tenant") & (CostBudget.scope_id == tenant)),
        )
    ).all()
    order = {"stack": 0, "project": 1, "tenant": 2}
    return sorted(rows, key=lambda b: order[b.scope])


def _parent(session: Session, tenant: str, scope: str, scope_id: str) -> CostBudget | None:
    if scope == "tenant":
        return None
    if scope == "stack":
        stack = session.get(Stack, scope_id)
        if stack is not None:
            own = session.scalar(
                select(CostBudget).where(
                    CostBudget.tenant_id == tenant, CostBudget.scope == "project", CostBudget.scope_id == stack.project_id
                )
            )
            if own is not None:
                return own
    return session.scalar(
        select(CostBudget).where(CostBudget.tenant_id == tenant, CostBudget.scope == "tenant", CostBudget.scope_id == tenant)
    )


def _children(session: Session, tenant: str, scope: str, scope_id: str) -> list[CostBudget]:
    if scope == "stack":
        return []
    q = select(CostBudget).where(CostBudget.tenant_id == tenant)
    if scope == "tenant":
        q = q.where(CostBudget.scope.in_(("project", "stack")))
    else:
        stacks = select(Stack.id).where(Stack.project_id == scope_id)
        q = q.where(CostBudget.scope == "stack", CostBudget.scope_id.in_(stacks))
    return list(session.scalars(q).all())


def check_nesting(session: Session, tenant: str, scope: str, scope_id: str, monthly_usd: float) -> None:
    """A budget fits inside its parent's and above its children's limits (409 otherwise)."""
    parent = _parent(session, tenant, scope, scope_id)
    if parent is not None and monthly_usd > parent.monthly_usd:
        raise ProblemError(
            409, "Budget above its parent", f"The {parent.scope} budget is {parent.monthly_usd:.2f} USD a month; this one cannot exceed it."
        )
    bigger = [c for c in _children(session, tenant, scope, scope_id) if c.monthly_usd > monthly_usd]
    if bigger:
        top = max(c.monthly_usd for c in bigger)
        raise ProblemError(
            409,
            "Budget below a budget inside it",
            f"{len(bigger)} budget(s) inside this {scope} allow up to {top:.2f} USD a month; lower them first.",
        )


# ---------------------------------------------------------------- enforcement and alerts


def record_alerts(session: Session, st: Status) -> list[BudgetAlert]:
    """Alerts newly raised for this month (each threshold and the forecast at most once). Commits nothing."""
    b = st.budget
    raised: list[BudgetAlert] = []
    known = {
        (a.kind, a.threshold)
        for a in session.scalars(select(BudgetAlert).where(BudgetAlert.budget_id == b.id, BudgetAlert.period == st.period.label))
    }
    used = st.spent_usd / b.monthly_usd if b.monthly_usd > 0 else (1.0 if st.spent_usd > 0 else 0.0)
    wanted = [("threshold", t) for t in sorted(b.thresholds) if used >= t]
    if st.projected_usd is not None and b.monthly_usd > 0 and st.projected_usd > b.monthly_usd and not st.reached:
        wanted.append(("forecast", 1.0))  # one forecast alert per month: the month will end above the limit
    for kind, threshold in wanted:
        if (kind, threshold) in known:
            continue
        alert = BudgetAlert(
            tenant_id=b.tenant_id,
            budget_id=b.id,
            period=st.period.label,
            kind=kind,
            threshold=threshold,
            spent_usd=round(st.spent_usd, 6),
            limit_usd=b.monthly_usd,
            projected_usd=None if st.projected_usd is None else round(st.projected_usd, 6),
        )
        try:
            with session.begin_nested():
                session.add(alert)
        except IntegrityError:
            continue  # raised at the same moment by another request
        raised.append(alert)
        log.warning(
            "budget alert: %s %s budget %s, %s %.2f of %.4f USD (%s)",
            kind, b.scope, b.id, st.period.label, threshold, b.monthly_usd, b.on_reach,
        )  # fmt: skip
    return raised


def _blocked_reason(st: Status) -> str:
    b = st.budget
    return (
        f"monthly_cost_budget: the {b.scope} budget of {b.monthly_usd:.2f} USD for {st.period.label} is spent "
        f"({st.spent_usd:.4f} USD, estimated)."
    )


def problem_for(session: Session, stack: Stack, models: list[tuple[str | None, str | None]]) -> str | None:
    """Why a budget does not allow a new run of this design now, or None. Records any alert due.

    - With a blocking budget in the chain, every model the run would call must be priced: a cost that cannot be
      estimated cannot be counted (fail closed, as ADR-0026).
    - The innermost budget that is spent and blocks wins the message."""
    chain = chain_for(session, stack.tenant_id, stack.project_id, stack.id)
    if not chain:
        return None
    reason: str | None = None
    for budget in chain:
        st = status_of(session, budget)
        record_alerts(session, st)
        if budget.on_reach != "block" or reason is not None:
            continue
        for kind, model in models:
            if not pricing.has_price(kind, model):
                reason = f"budget_unverifiable: {kind}/{model} has no price, so the {budget.scope} monthly budget cannot be checked."
                break
        if reason is None and st.reached:
            reason = _blocked_reason(st)
    session.commit()
    return reason


def enforce(session: Session, stack: Stack, models: list[tuple[str | None, str | None]]) -> None:
    """Refuse a run when a blocking monthly budget is spent (429) or cannot be checked (422)."""
    reason = problem_for(session, stack, models)
    if reason is None:
        return
    if reason.startswith("budget_unverifiable"):
        raise ProblemError(422, "Monthly budget cannot be checked", reason)
    raise ProblemError(429, "Monthly cost budget reached", reason)


def models_of(nodes: list[Any]) -> list[tuple[str | None, str | None]]:
    """(kind, model id) of plan nodes (answering model, fallbacks, judge) for the price check."""
    out: list[tuple[str | None, str | None]] = []
    for node in nodes:
        try:
            kind: str | None = model_kind(node.component)
        except RuntimeFailure:
            kind = None
        out.append((kind, str(node.config.get("modelId") or "") or None))
    return out


# ---------------------------------------------------------------- what drives the spend


def drivers(session: Session, budget: CostBudget, now: datetime | None = None) -> dict[str, Any]:
    """Where this month's spend goes, and opportunities found by fixed rules (ADR-0045). Figures and names only:
    designs, versions, models, sources. Suggestions are data for a person to act on; nothing is changed here."""
    st = status_of(session, budget, now)
    period = st.period
    runs = session.execute(
        _run_query(budget, period).with_only_columns(
            Run.stack_id, Run.revision, Run.source, Run.model, Run.cost_usd, Run.input_tokens, Run.output_tokens
        )
    ).all()
    scores = session.execute(_score_query(budget, period).with_only_columns(EvalScore.stack_id, EvalScore.source, EvalScore.cost_usd)).all()
    names = dict(session.execute(select(Stack.id, Stack.name).where(Stack.tenant_id == budget.tenant_id)).all())

    def bucket() -> dict[str, float]:
        return {"usd": 0.0, "runs": 0, "inputTokens": 0, "outputTokens": 0}

    by_stack: dict[str, dict[str, float]] = defaultdict(bucket)
    by_model: dict[str, dict[str, float]] = defaultdict(bucket)
    by_source: dict[str, dict[str, float]] = defaultdict(bucket)
    by_version: dict[tuple[str, int], dict[str, float]] = defaultdict(bucket)
    for stack_id, revision, source, model, cost, tin, tout in runs:
        usd = cost or 0.0
        for b in (by_stack[stack_id], by_model[model or "unknown"], by_source[source], by_version[(stack_id, revision)]):
            b["usd"] += usd
            b["runs"] += 1
            b["inputTokens"] += tin or 0
            b["outputTokens"] += tout or 0
    for stack_id, _source, cost in scores:
        by_source["judge"]["usd"] += cost or 0.0
        by_source["judge"]["runs"] += 1
        by_stack[stack_id]["usd"] += cost or 0.0
    total = sum(b["usd"] for b in by_source.values())

    def rows(groups: dict[Any, dict[str, float]], label: Any) -> list[dict[str, Any]]:
        out = [{**label(k), **{k2: (round(v, 6) if k2 == "usd" else int(v)) for k2, v in g.items()}} for k, g in groups.items()]
        for r in out:
            r["share"] = round(r["usd"] / total, 4) if total > 0 else 0.0
        return sorted(out, key=lambda r: -r["usd"])

    result = {
        "budget": st.out(),
        "totalUsd": round(total, 6),
        "byDesign": rows(by_stack, lambda k: {"stackId": k, "name": names.get(k)}),
        "byVersion": rows(by_version, lambda k: {"stackId": k[0], "name": names.get(k[0]), "revision": k[1]}),
        "byModel": rows(by_model, lambda k: {"model": k}),
        "bySource": rows(by_source, lambda k: {"source": k}),
    }
    result["opportunities"] = _opportunities(session, budget, st, result, total)
    return result


def _opportunities(session: Session, budget: CostBudget, st: Status, d: dict[str, Any], total: float) -> list[dict[str, Any]]:
    """Fixed, explainable rules. Each item: {rule, severity, subject, evidence, suggestion}."""
    out: list[dict[str, Any]] = []
    if st.projected_usd is not None and st.projected_usd > budget.monthly_usd and not st.reached:
        out.append(
            {
                "rule": "forecast_over_limit",
                "severity": "high" if budget.on_reach == "block" else "medium",
                "subject": {"scope": budget.scope, "scopeId": budget.scope_id},
                "evidence": {"projectedUsd": round(st.projected_usd, 4), "limitUsd": budget.monthly_usd, "exhaustsOn": st.exhausts_on()},
                "suggestion": "At this rate the month ends above the limit. Look at the largest designs and models below before it blocks.",
            }
        )
    if st.without_estimate:
        out.append(
            {
                "rule": "spend_without_estimate",
                "severity": "medium",
                "subject": {"scope": budget.scope, "scopeId": budget.scope_id},
                "evidence": {"items": st.without_estimate},
                "suggestion": "Some runs or judge calls have no cost estimate (a model missing from the price table), "
                "so the spend shown is low.",
            }
        )
    if total <= 0:
        return out
    evaluation = sum(r["usd"] for r in d["bySource"] if r["source"] in ("eval", "judge"))
    if evaluation / total > 0.4:
        out.append(
            {
                "rule": "evaluation_share",
                "severity": "medium",
                "subject": {"source": "eval+judge"},
                "evidence": {"share": round(evaluation / total, 4), "usd": round(evaluation, 4)},
                "suggestion": "Evaluation and judging are most of the spend: lower the judge sampleRate, run fewer "
                "repetitions, or cap them with runtime.maxDailyEvaluationCostUsd.",
            }
        )
    top = d["byDesign"][0]
    if len(d["byDesign"]) > 1 and top["share"] > 0.6:
        out.append(
            {
                "rule": "concentration",
                "severity": "low",
                "subject": {"stackId": top["stackId"], "name": top["name"]},
                "evidence": {"share": top["share"], "usd": top["usd"]},
                "suggestion": "One design takes most of the spend: give it its own budget, or start the optimisation there.",
            }
        )
    for m in d["byModel"]:
        runs = m["runs"] or 1
        avg_in = m["inputTokens"] / runs
        if m["share"] >= 0.2 and avg_in > 6000 and m["inputTokens"] > 8 * max(m["outputTokens"], 1):
            out.append(
                {
                    "rule": "large_context",
                    "severity": "medium",
                    "subject": {"model": m["model"]},
                    "evidence": {"avgInputTokens": round(avg_in), "share": m["share"]},
                    "suggestion": "Most of this model's cost is input: fewer or shorter passages (topK, tokenBudget, "
                    "reranking) or shorter instructions.",
                }
            )
    out += _cheaper_model_evidence(session, budget, d)
    return out


def _cheaper_model_evidence(session: Session, budget: CostBudget, d: dict[str, Any]) -> list[dict[str, Any]]:
    """From the latest finished evaluation of each design in scope with enough cases (MIN_COMPARISON_CASES per
    target): a target at no more than half the cost per case that passed at least as many cases as a costlier one."""
    from iakare_api.runtime import evaluation  # evaluation imports this module

    out: list[dict[str, Any]] = []
    for stack_id in [r["stackId"] for r in d["byDesign"]][:20]:
        runs = session.scalars(
            select(EvalRun)
            .where(EvalRun.tenant_id == budget.tenant_id, EvalRun.stack_id == stack_id, EvalRun.status == "succeeded")
            .order_by(EvalRun.created_at.desc())
            .limit(5)
        ).all()
        for run in runs:
            targets = evaluation.report(session, run).get("targets") or {}
            priced = [
                (label, t)
                for label, t in targets.items()
                if (t.get("cost") or {}).get("perCaseUsd")
                and (t.get("passRate") or {}).get("value") is not None
                and (t["passRate"].get("denominator") or 0) >= MIN_COMPARISON_CASES
            ]
            if len(priced) < 2:
                continue  # too few cases to compare: look at an older evaluation
            for cheap_label, cheap in priced:
                for dear_label, dear in priced:
                    ratio = dear["cost"]["perCaseUsd"] / cheap["cost"]["perCaseUsd"]
                    if ratio >= 2 and cheap["passRate"]["value"] >= dear["passRate"]["value"]:
                        cp, dp = cheap["passRate"], dear["passRate"]
                        out.append(
                            {
                                "rule": "cheaper_target_as_good",
                                "severity": "medium",
                                "subject": {"stackId": stack_id, "evaluationRun": run.id},
                                "evidence": {
                                    "cheaper": cheap_label,
                                    "costlier": dear_label,
                                    "costRatio": round(ratio, 1),
                                    "passed": {
                                        cheap_label: f"{cp.get('numerator')}/{cp.get('denominator')}",
                                        dear_label: f"{dp.get('numerator')}/{dp.get('denominator')}",
                                    },
                                },
                                "suggestion": f"In an evaluation of {cp.get('denominator')} cases, {cheap_label} passed at least as "
                                f"many as {dear_label} at 1/{ratio:.0f} of the cost per case. Consider serving "
                                f"{cheap_label}'s version.",
                            }
                        )
            break
    return out


def project_of_scope(session: Session, tenant: str, scope: str, scope_id: str) -> str | None:
    """The project a budget's scope belongs to (None for a tenant budget); 404 when it does not exist here."""
    if scope == "tenant":
        if scope_id != tenant:
            raise ProblemError(404, "Tenant not found")
        return None
    if scope == "project":
        project = session.get(Project, scope_id)
        if project is None or project.tenant_id != tenant:
            raise ProblemError(404, "Project not found")
        return project.id
    stack = session.get(Stack, scope_id)
    if stack is None or stack.tenant_id != tenant:
        raise ProblemError(404, "Stack not found")
    return stack.project_id
