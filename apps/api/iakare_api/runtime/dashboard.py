"""Runs view aggregates (ADR-0027): per UTC day and per version and model, from stored run rows and judge scores.

Only stored numbers are aggregated: every day of the window is present (no runs: zeros and null latency, never an
interpolated value), a cost total is given only when every run has an estimate (ADR-0022), and requests and
evaluation turns are never mixed.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.models import EvalScore, Run, Stack
from iakare_api.runtime.scoring import _cost_sum

Source = Literal["request", "eval"]
MAX_DAYS = 90


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(1, math.ceil(q / 100 * len(ordered))) - 1], 1)


def _figures(runs: list[Run], scores: dict[str, list[EvalScore]]) -> dict[str, Any]:
    """Volume, errors, latency, tokens, cost and judged means of a group of runs."""
    failed = sum(1 for r in runs if r.status != "succeeded")
    latencies = [r.latency_ms for r in runs if r.status == "succeeded"]
    judged: dict[str, list[float]] = defaultdict(list)
    sampled = evaluated = 0
    for r in runs:
        rows = scores.get(r.id, [])
        if rows:
            sampled += 1
        done = [s for s in rows if s.status == "evaluated" and s.score is not None]
        evaluated += 1 if done else 0
        for s in done:
            judged[s.metric].append(float(s.score))  # type: ignore[arg-type]
    return {
        "runs": len(runs),
        "failed": failed,
        "errorRate": {"value": round(failed / len(runs), 4) if runs else None, "numerator": failed, "denominator": len(runs)},
        "latencyMs": {"p50": _percentile(latencies, 50), "p95": _percentile(latencies, 95), "runs": len(latencies)},
        "tokens": {"input": sum(r.input_tokens or 0 for r in runs), "output": sum(r.output_tokens or 0 for r in runs)},
        "cost": _cost_sum([r.cost_usd for r in runs], [r.cost_note for r in runs]),
        "judged": {m: {"mean": round(sum(v) / len(v), 4), "scored": len(v)} for m, v in sorted(judged.items())},
        "coverage": {"sampled": sampled, "evaluated": evaluated},
    }


def build(session: Session, stack: Stack, days: int, source: Source, now: datetime | None = None) -> dict[str, Any]:
    days = max(1, min(days, MAX_DAYS))
    today = (now or datetime.now(UTC)).astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=days - 1)
    runs = list(
        session.scalars(select(Run).where(Run.stack_id == stack.id, Run.source == source, Run.created_at >= since).order_by(Run.created_at))
    )
    scores: dict[str, list[EvalScore]] = defaultdict(list)
    if runs:
        rows = session.scalars(select(EvalScore).where(EvalScore.stack_id == stack.id, EvalScore.created_at >= since))
        ids = {r.id for r in runs}
        for s in rows:
            if s.run_id in ids:
                scores[s.run_id].append(s)

    by_day: dict[str, list[Run]] = defaultdict(list)
    by_version: dict[tuple[int, str], list[Run]] = defaultdict(list)
    for r in runs:
        by_day[_utc(r.created_at).date().isoformat()].append(r)
        by_version[(r.revision, r.model or "unknown")].append(r)
    series = []
    for i in range(days):
        day = (since + timedelta(days=i)).date().isoformat()
        series.append({"day": day} | _figures(by_day.get(day, []), scores))
    versions = []
    for (revision, model), group in sorted(by_version.items(), key=lambda kv: (-kv[0][0], kv[0][1])):
        codes = Counter(r.error_code or "unknown" for r in group if r.status != "succeeded")
        versions.append({"revision": revision, "model": model, "errorsByCode": dict(sorted(codes.items()))} | _figures(group, scores))
    codes = Counter(r.error_code or "unknown" for r in runs if r.status != "succeeded")
    return {
        "window": {"days": days, "since": since.isoformat(), "until": (today + timedelta(days=1)).isoformat(), "timezone": "UTC"},
        "source": source,
        "population": (
            "real requests on saved versions" if source == "request" else "offline evaluation turns (a dataset, not real traffic)"
        ),
        "totals": _figures(runs, scores) | {"errorsByCode": dict(sorted(codes.items()))},
        "daily": series,
        "byVersion": versions,
    }


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
