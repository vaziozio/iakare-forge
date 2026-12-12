"""Runs view aggregates (ADR-0027): per UTC day and per version and model, from stored run rows and judge scores.

Only stored numbers are aggregated: every day of the window is present (no runs: zeros and null latency, never an
interpolated value), a cost total is given only when every run has an estimate (ADR-0022), and requests and
evaluation turns are never mixed.

Pre-aggregation (ADR-0042): a UTC day that ended more than `GRACE` ago is read from `run_rollups`, one row per
version and model, computed from the runs the first time a view needs it. Only the open days are read run by run.
Every figure is a mergeable sum, so days, versions and the window total are the same merge of the same groups.
Latency percentiles come from a log histogram whose buckets are `BUCKET_RATIO` wide: the value shown is the upper
bound of the bucket that holds the percentile, at most 2% above the exact value, for open and closed days alike.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from iakare_api.models import EvalScore, Run, RunRollup, Stack
from iakare_api.runtime.scoring import _NOT_RECORDED

Source = Literal["request", "eval"]
MAX_DAYS = 90
GRACE = timedelta(hours=1)  # online scores of a day's last runs are written within minutes; then the day is closed
BUCKET_RATIO = 1.02
ROLLUP_VERSION = 1  # bump when the stored figures change; older rows are recomputed
_LOG_RATIO = math.log(BUCKET_RATIO)


def _bucket(ms: float) -> int:
    return 0 if ms <= 1 else math.ceil(math.log(ms) / _LOG_RATIO - 1e-9)


def _bucket_ms(index: int) -> float:
    return round(BUCKET_RATIO**index, 1)


@dataclass
class Agg:
    """Mergeable figures of a group of runs."""

    runs: int = 0
    failed: int = 0
    latency: Counter[int] = field(default_factory=Counter)  # histogram bucket -> succeeded runs
    tokens_in: int = 0
    tokens_out: int = 0
    priced_usd: float = 0.0
    with_estimate: int = 0
    without_estimate: int = 0
    missing_reason: str | None = None
    prices: set[str] = field(default_factory=set)
    judged: dict[str, list[float]] = field(default_factory=dict)  # metric -> [sum, scored]
    sampled: int = 0
    evaluated: int = 0
    errors: Counter[str] = field(default_factory=Counter)

    def add_run(self, run: Run, scores: list[EvalScore]) -> None:
        self.runs += 1
        if run.status != "succeeded":
            self.failed += 1
            self.errors[run.error_code or "unknown"] += 1
        else:
            self.latency[_bucket(run.latency_ms)] += 1
        self.tokens_in += run.input_tokens or 0
        self.tokens_out += run.output_tokens or 0
        if run.cost_usd is None:
            self.without_estimate += 1
            self.missing_reason = self.missing_reason or run.cost_note
        else:
            self.with_estimate += 1
            self.priced_usd += run.cost_usd
            if run.cost_note:
                self.prices.add(run.cost_note)
        if scores:
            self.sampled += 1
        done = [s for s in scores if s.status == "evaluated" and s.score is not None]
        self.evaluated += 1 if done else 0
        for s in done:
            entry = self.judged.setdefault(s.metric, [0.0, 0])
            entry[0] += float(s.score)  # type: ignore[arg-type]
            entry[1] += 1

    def merge(self, other: Agg) -> Agg:
        self.runs += other.runs
        self.failed += other.failed
        self.latency.update(other.latency)
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.priced_usd += other.priced_usd
        self.with_estimate += other.with_estimate
        self.without_estimate += other.without_estimate
        self.missing_reason = self.missing_reason or other.missing_reason
        self.prices |= other.prices
        for metric, (total, n) in other.judged.items():
            entry = self.judged.setdefault(metric, [0.0, 0])
            entry[0] += total
            entry[1] += n
        self.sampled += other.sampled
        self.evaluated += other.evaluated
        self.errors.update(other.errors)
        return self

    def _percentile(self, q: float) -> float | None:
        n = sum(self.latency.values())
        if not n:
            return None
        rank, seen = max(1, math.ceil(q / 100 * n)), 0
        for index in sorted(self.latency):
            seen += self.latency[index]
            if seen >= rank:
                return _bucket_ms(index)
        return None  # pragma: no cover - the counts add up to n

    def figures(self) -> dict[str, Any]:
        n = self.runs
        total = None if self.without_estimate or not n else round(self.priced_usd, 10)
        return {
            "runs": n,
            "failed": self.failed,
            "errorRate": {"value": round(self.failed / n, 4) if n else None, "numerator": self.failed, "denominator": n},
            "latencyMs": {
                "p50": self._percentile(50),
                "p95": self._percentile(95),
                "runs": sum(self.latency.values()),
                "resolution": f"histogram, upper bound within {round((BUCKET_RATIO - 1) * 100)}%",
            },
            "tokens": {"input": self.tokens_in, "output": self.tokens_out},
            "cost": {
                "usd": 0.0 if not n else total,
                "meanUsd": round(total / n, 10) if total is not None and n else None,
                "partialUsd": round(self.priced_usd, 10),
                "withEstimate": self.with_estimate,
                "withoutEstimate": self.without_estimate,
                "reason": (self.missing_reason or _NOT_RECORDED) if self.without_estimate else None,
                "prices": sorted(self.prices),
                "estimated": True,
            },
            "judged": {m: {"mean": round(t / c, 4), "scored": int(c)} for m, (t, c) in sorted(self.judged.items())},
            "coverage": {"sampled": self.sampled, "evaluated": self.evaluated},
        }

    def dump(self) -> dict[str, Any]:
        return {
            "v": ROLLUP_VERSION,
            "runs": self.runs,
            "failed": self.failed,
            "latency": {str(k): v for k, v in self.latency.items()},
            "tokensIn": self.tokens_in,
            "tokensOut": self.tokens_out,
            "pricedUsd": self.priced_usd,
            "withEstimate": self.with_estimate,
            "withoutEstimate": self.without_estimate,
            "missingReason": self.missing_reason,
            "prices": sorted(self.prices),
            "judged": self.judged,
            "sampled": self.sampled,
            "evaluated": self.evaluated,
            "errors": dict(self.errors),
        }

    @classmethod
    def load(cls, d: dict[str, Any]) -> Agg:
        return cls(
            runs=d["runs"],
            failed=d["failed"],
            latency=Counter({int(k): v for k, v in d["latency"].items()}),
            tokens_in=d["tokensIn"],
            tokens_out=d["tokensOut"],
            priced_usd=d["pricedUsd"],
            with_estimate=d["withEstimate"],
            without_estimate=d["withoutEstimate"],
            missing_reason=d["missingReason"],
            prices=set(d["prices"]),
            judged={m: [float(v[0]), int(v[1])] for m, v in d["judged"].items()},
            sampled=d["sampled"],
            evaluated=d["evaluated"],
            errors=Counter(d["errors"]),
        )


Groups = dict[tuple[str, int, str], Agg]  # (day, revision, model) -> figures


def _from_runs(session: Session, stack: Stack, source: Source, since: datetime, until: datetime) -> Groups:
    """Group the runs created in [since, until) by day, version and model (the slow path: one row per run)."""
    window = (Run.stack_id == stack.id, Run.source == source, Run.created_at >= since, Run.created_at < until)
    runs = session.scalars(select(Run).where(*window)).all()
    scores: dict[str, list[EvalScore]] = defaultdict(list)
    if runs:
        run_ids = select(Run.id).where(*window).scalar_subquery()
        for s in session.scalars(select(EvalScore).where(EvalScore.run_id.in_(run_ids))):
            scores[s.run_id].append(s)
    groups: Groups = defaultdict(Agg)
    for r in runs:
        groups[(_utc(r.created_at).date().isoformat(), r.revision, r.model or "unknown")].add_run(r, scores.get(r.id, []))
    return dict(groups)


def _closed_days(session: Session, stack: Stack, source: Source, days: list[datetime]) -> Groups:
    """The groups of closed days, from `run_rollups`; days not materialized yet are computed once and stored."""
    names = [d.date().isoformat() for d in days]
    rows = session.scalars(
        select(RunRollup).where(RunRollup.stack_id == stack.id, RunRollup.source == source, RunRollup.day.in_(names))
    ).all()
    groups: Groups = {}
    done: set[str] = set()
    for row in rows:
        if row.data.get("v") != ROLLUP_VERSION:
            continue
        if row.revision == 0 and row.model == "":
            done.add(row.day)
        else:
            groups[(row.day, row.revision, row.model)] = Agg.load(row.data)
    missing = [d for d in days if d.date().isoformat() not in done]
    if not missing:
        return groups
    fresh = _from_runs(session, stack, source, min(missing), max(missing) + timedelta(days=1))
    missing_names = {d.date().isoformat() for d in missing}
    fresh = {k: v for k, v in fresh.items() if k[0] in missing_names}
    stale = [r.id for r in rows if r.day in missing_names]
    try:
        if stale:  # deleted before the inserts: the unit of work would insert first and hit the unique group key
            session.execute(delete(RunRollup).where(RunRollup.id.in_(stale)))
        rows_to_add = [(day, revision, model, agg) for (day, revision, model), agg in fresh.items()]
        rows_to_add += [(day, 0, "", Agg()) for day in sorted(missing_names)]  # the "materialized" marker of each day
        for day, revision, model, agg in rows_to_add:
            session.add(
                RunRollup(
                    tenant_id=stack.tenant_id, stack_id=stack.id, source=source, day=day, revision=revision, model=model, data=agg.dump()
                )
            )
        session.commit()
    except IntegrityError:  # another view materialized the same days at the same time: its rows are equivalent
        session.rollback()
    return groups | fresh


def build(session: Session, stack: Stack, days: int, source: Source, now: datetime | None = None) -> dict[str, Any]:
    days = max(1, min(days, MAX_DAYS))
    current = (now or datetime.now(UTC)).astimezone(UTC)
    today = current.replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=days - 1)
    window = [since + timedelta(days=i) for i in range(days)]
    closed = [d for d in window if d + timedelta(days=1) + GRACE <= current]
    open_from = (closed[-1] + timedelta(days=1)) if closed else since
    groups = _closed_days(session, stack, source, closed) if closed else {}
    groups |= _from_runs(session, stack, source, open_from, today + timedelta(days=1))

    by_day: dict[str, Agg] = defaultdict(Agg)
    by_version: dict[tuple[int, str], Agg] = defaultdict(Agg)
    totals = Agg()
    for (day, revision, model), agg in groups.items():
        by_day[day].merge(agg)
        by_version[(revision, model)].merge(agg)
        totals.merge(agg)
    series = [{"day": d.date().isoformat()} | by_day.get(d.date().isoformat(), Agg()).figures() for d in window]
    versions = [
        {"revision": revision, "model": model, "errorsByCode": dict(sorted(agg.errors.items()))} | agg.figures()
        for (revision, model), agg in sorted(by_version.items(), key=lambda kv: (-kv[0][0], kv[0][1]))
        if agg.runs
    ]
    return {
        "window": {"days": days, "since": since.isoformat(), "until": (today + timedelta(days=1)).isoformat(), "timezone": "UTC"},
        "source": source,
        "population": (
            "real requests on saved versions" if source == "request" else "offline evaluation turns (a dataset, not real traffic)"
        ),
        "totals": totals.figures() | {"errorsByCode": dict(sorted(totals.errors.items()))},
        "daily": series,
        "byVersion": versions,
        "preaggregated": {"closedDays": len(closed), "openDays": days - len(closed), "grace": "PT1H"},
    }


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
