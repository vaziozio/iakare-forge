"""Evaluation run configuration, aggregated report, comparison and gate (ADR-0018, BACKLOG M4-7..M4-9).

Pure functions over stored per-case results: the API, the CLI and tests compute the same numbers. Only measured
values are reported; every rate carries its denominator, and a metric that could not be measured is None.
"""

from __future__ import annotations

import math
import random
import statistics
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

BOOTSTRAP_SEED = 20261208
BOOTSTRAP_RESAMPLES = 2000
MIN_PAIRED_CASES = 10
MAX_TARGETS = 4
MAX_REPETITIONS = 10

Metric = Literal[
    "passRate",
    "assertionPassRate",
    "writesWithoutConfirmation",
    "providerErrorRate",
    "agentTimeoutRate",
    "errorRate",
    "flakyCases",
    "faithfulness",
    "answerRelevance",
    "taskSuccess",
    "recallAtK",
    "mrr",
    "ndcgAtK",
    "exactMatch",
]
# Judged metrics (ADR-0021): mean score over the turns the judge scored; `minCases` of a policy is then the minimum
# number of scored turns.
JUDGED: dict[str, str] = {"faithfulness": "faithfulness", "answerRelevance": "answer_relevance", "taskSuccess": "task_success"}
# Codes a provider (model, embeddings, MCP server) causes; a timeout of the agent's own deadline is counted apart
# (agentTimeoutRate), and every error of any kind in errorRate (BACKLOG M4-11).
PROVIDER_ERROR_CODES = frozenset({"rate_limited", "unavailable", "timeout", "exhausted"})
# Label-based metrics (ADR-0029): mean over the turns the dataset labels; `minCases` is then the minimum number of
# labeled turns that were measured.
LABELED = ("recallAtK", "mrr", "ndcgAtK", "exactMatch")
JudgedMetricName = Literal["faithfulness", "answer_relevance"]
Op = Literal[">=", "<=", "==", ">", "<"]
GateStatus = Literal["pass", "fail", "insufficient"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Target(_Strict):
    """A saved revision to evaluate; another stack of the same project may be named to compare designs or models."""

    revision: int | None = Field(default=None, ge=1)  # None: the latest saved revision when the run starts
    stackId: str | None = None
    label: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.:-]{0,39}$")] | None = None


class ToolkitEnvironment(_Strict):
    baseUrl: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    sandbox: bool = False  # writes run only against a toolkit declared as a sandbox
    resetTool: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")] | None = None

    @model_validator(mode="after")
    def _reset_needs_sandbox(self) -> ToolkitEnvironment:
        if self.resetTool and not self.sandbox:
            raise ValueError("resetTool is only called on a toolkit declared as a sandbox")
        return self


class Environment(_Strict):
    toolkits: dict[str, ToolkitEnvironment] = Field(default_factory=dict, max_length=10)


class Policy(_Strict):
    metric: Metric
    op: Op
    value: float
    minCases: int = Field(default=1, ge=1, le=10_000)
    target: str | None = None  # a target label; None: every target


class RunConfig(_Strict):
    datasetId: str
    targets: list[Target] = Field(min_length=1, max_length=MAX_TARGETS)
    repetitions: int = Field(default=1, ge=1, le=MAX_REPETITIONS)
    environment: Environment = Field(default_factory=Environment)
    policies: list[Policy] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=10)  # run only cases with one of these tags
    # Judged on every answered turn by the evaluator's judge of the first target (ADR-0021).
    judgedMetrics: list[JudgedMetricName] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def _unique_metrics(self) -> RunConfig:
        if len(set(self.judgedMetrics)) != len(self.judgedMetrics):
            raise ValueError("judgedMetrics has duplicates")
        return self


def _rate(num: int, den: int) -> dict[str, Any]:
    return {"value": round(num / den, 4) if den else None, "numerator": num, "denominator": den}


def _percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile; None without data."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return round(ordered[rank - 1], 1)


def summarize(results: list[dict[str, Any]], repetitions: int) -> dict[str, Any]:
    """Metrics of one target from its stored results (one row per case and repetition)."""
    by_case: dict[str, list[bool]] = defaultdict(list)
    assertions_total = assertions_passed = turns = turn_errors = provider_errors = agent_timeouts = writes = 0
    codes: Counter[str] = Counter()
    latencies: list[float] = []
    tokens_in = tokens_out = 0
    tokens_missing = 0
    judged: dict[str, list[dict[str, Any]]] = defaultdict(list)
    labeled: dict[str, list[float]] = defaultdict(list)
    skipped_labels = 0
    cost = _CostSum()
    for r in results:
        by_case[r["caseId"]].append(bool(r["passed"]))
        writes += int(r.get("writesWithoutConfirmation") or 0)
        for t in r.get("turns", []):
            turns += 1
            if t.get("errorCode"):
                turn_errors += 1
                codes[str(t["errorCode"])] += 1
                if t.get("agentDeadline"):
                    agent_timeouts += 1
                elif t["errorCode"] in PROVIDER_ERROR_CODES:
                    provider_errors += 1
            else:
                latencies.append(float(t.get("latencyMs") or 0.0))
            if t.get("inputTokens") is None and not t.get("errorCode"):
                tokens_missing += 1
            tokens_in += int(t.get("inputTokens") or 0)
            tokens_out += int(t.get("outputTokens") or 0)
            for a in t.get("assertions", []):
                assertions_total += 1
                assertions_passed += int(bool(a["passed"]))
            cost.turn(t)
            for o in t.get("judged", []):
                judged[str(o["metric"])].append(o)
                cost.judge(o)
            ret = t.get("retrieval")
            if ret and ret.get("status") == "evaluated":
                for name in ("recallAtK", "mrr", "ndcgAtK"):
                    if ret.get(name) is not None:
                        labeled[name].append(float(ret[name]))
            elif ret:
                skipped_labels += 1
            if t.get("exactMatch") is not None:
                labeled["exactMatch"].append(float(bool(t["exactMatch"])))
    executions = sum(len(v) for v in by_case.values())
    passed = sum(sum(v) for v in by_case.values())
    per_case = {cid: {"passed": sum(v), "runs": len(v)} for cid, v in sorted(by_case.items())}
    flaky = sorted(cid for cid, v in by_case.items() if 0 < sum(v) < len(v))
    return (
        {
            "cases": len(by_case),
            "executions": executions,
            "expectedExecutions": len(by_case) * repetitions,
            "passRate": _rate(passed, executions),
            "assertionPassRate": _rate(assertions_passed, assertions_total),
            "writesWithoutConfirmation": writes,
            "providerErrorRate": _rate(provider_errors, turns),
            "agentTimeoutRate": _rate(agent_timeouts, turns),
            "errorRate": _rate(turn_errors, turns),
            "errorsByCode": dict(sorted(codes.items())),
            "flakyCases": flaky,
            "latencyMs": {"p50": _percentile(latencies, 50), "p95": _percentile(latencies, 95), "turns": len(latencies)},
            "tokens": {"input": tokens_in, "output": tokens_out, "turnsWithoutUsage": tokens_missing},
            "cost": cost.out(executions),
            "perCase": per_case,
            "labelsSkipped": skipped_labels,
        }
        | {name: _judged(judged.get(metric, [])) for name, metric in JUDGED.items()}
        | {name: _labeled(labeled.get(name, [])) for name in LABELED}
    )


def _labeled(values: list[float]) -> dict[str, Any] | None:
    """Mean over the labeled turns that were measured; None when the dataset labels none."""
    if not values:
        return None
    return {"value": round(statistics.fmean(values), 4), "measured": len(values)}


class _CostSum:
    """Estimated cost of a target (ADR-0022): model calls of its turns and judge calls apart. A total is given only
    when every part has an estimate; otherwise None, with how many parts lack one and the first reason."""

    def __init__(self) -> None:
        self.model = self.judge_usd = 0.0
        self.turns_missing = self.judge_missing = 0
        self.reason: str | None = None
        self.prices: set[str] = set()

    def turn(self, t: dict[str, Any]) -> None:
        if t.get("costUsd") is None:
            self.turns_missing += 1
            self.reason = self.reason or str(t.get("costNote") or "not estimated")
        else:
            self.model += float(t["costUsd"])
            if t.get("costNote"):
                self.prices.add(str(t["costNote"]))

    def judge(self, o: dict[str, Any]) -> None:
        if "costUsd" not in o:  # results stored before cost was recorded
            self.judge_missing += 1
        elif o["costUsd"] is None:
            self.judge_missing += 1
            self.reason = self.reason or "judge model not in the price table"
        else:
            self.judge_usd += float(o["costUsd"])

    def out(self, executions: int) -> dict[str, Any]:
        model = None if self.turns_missing else round(self.model, 10)
        judge = None if self.judge_missing else round(self.judge_usd, 10)
        total = None if model is None or judge is None else round(model + judge, 10)
        return {
            "usd": total,
            "modelUsd": model,
            "judgeUsd": judge,
            "perCaseUsd": round(total / executions, 10) if total is not None and executions else None,
            "turnsWithoutEstimate": self.turns_missing,
            "judgeScoresWithoutEstimate": self.judge_missing,
            "reason": self.reason,
            "prices": sorted(self.prices),
            "estimated": True,
        }


def _judged(outcomes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Mean of the scores the judge gave, with what was skipped or failed and why; None when never asked."""
    if not outcomes:
        return None
    scores = [float(o["score"]) for o in outcomes if o["status"] == "evaluated" and o.get("score") is not None]
    reasons = Counter(f"{o['status']}:{o.get('reason')}" for o in outcomes if o["status"] != "evaluated")
    return {
        "value": round(statistics.fmean(scores), 4) if scores else None,
        "scored": len(scores),
        "asked": len(outcomes),
        "skipped": sum(1 for o in outcomes if o["status"] == "skipped"),
        "failed": sum(1 for o in outcomes if o["status"] == "failed"),
        "reasons": dict(sorted(reasons.items())),
    }


def paired_difference(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Pass rate of b minus a over the cases both ran (per-case pass fraction), with a bootstrap 95% interval."""
    common = sorted(set(a["perCase"]) & set(b["perCase"]))
    diffs = [
        b["perCase"][c]["passed"] / b["perCase"][c]["runs"] - a["perCase"][c]["passed"] / a["perCase"][c]["runs"]
        for c in common
        if a["perCase"][c]["runs"] and b["perCase"][c]["runs"]
    ]
    out: dict[str, Any] = {"pairedCases": len(diffs), "difference": round(statistics.fmean(diffs), 4) if diffs else None}
    if len(diffs) < MIN_PAIRED_CASES:
        out["interval95"] = None
        out["note"] = f"not enough paired cases for an interval (at least {MIN_PAIRED_CASES})"
        return out
    rng = random.Random(BOOTSTRAP_SEED)  # noqa: S311 - a reproducible resample, not a secret
    means = sorted(statistics.fmean(rng.choices(diffs, k=len(diffs))) for _ in range(BOOTSTRAP_RESAMPLES))
    lo = means[int(0.025 * BOOTSTRAP_RESAMPLES)]
    hi = means[int(0.975 * BOOTSTRAP_RESAMPLES) - 1]
    out["interval95"] = [round(lo, 4), round(hi, 4)]
    out["method"] = f"paired bootstrap, {BOOTSTRAP_RESAMPLES} resamples, seed {BOOTSTRAP_SEED}"
    return out


def metric_value(summary: dict[str, Any], metric: Metric) -> float | None:
    value = summary.get(metric)
    if isinstance(value, dict):
        v = value.get("value")
        return None if v is None else float(v)
    if isinstance(value, list):
        return float(len(value))
    return None if value is None else float(value)


def _compare(value: float, op: Op, limit: float) -> bool:
    return {
        ">=": value >= limit,
        "<=": value <= limit,
        "==": math.isclose(value, limit, abs_tol=1e-9),
        ">": value > limit,
        "<": value < limit,
    }[op]


def gate(summaries: dict[str, dict[str, Any]], policies: list[Policy], *, complete: bool) -> dict[str, Any]:
    """Each policy on each target it names. Missing evidence never passes: too few cases, an unmeasured metric or an
    unfinished run are `insufficient`."""
    checks: list[dict[str, Any]] = []
    for p in policies:
        targets = [p.target] if p.target else list(summaries)
        for label in targets:
            s = summaries.get(label)
            check: dict[str, Any] = {"metric": p.metric, "op": p.op, "value": p.value, "minCases": p.minCases, "target": label}
            measured = metric_value(s, p.metric) if s else None
            check["measured"] = measured
            if s is None:
                check |= {"status": "insufficient", "reason": "no such target"}
            elif not complete:
                check |= {"status": "insufficient", "reason": "the run did not finish"}
            elif p.metric in JUDGED and (s.get(p.metric) or {}).get("scored", 0) < p.minCases:
                scored = (s.get(p.metric) or {}).get("scored", 0)
                check |= {"status": "insufficient", "reason": f"{scored} scored turn(s), the policy needs {p.minCases}"}
            elif p.metric in LABELED and (s.get(p.metric) or {}).get("measured", 0) < p.minCases:
                measured_turns = (s.get(p.metric) or {}).get("measured", 0)
                check |= {"status": "insufficient", "reason": f"{measured_turns} labeled turn(s) measured, the policy needs {p.minCases}"}
            elif p.metric not in JUDGED and p.metric not in LABELED and s["cases"] < p.minCases:
                check |= {"status": "insufficient", "reason": f"{s['cases']} case(s), the policy needs {p.minCases}"}
            elif measured is None:
                check |= {"status": "insufficient", "reason": "the metric could not be measured"}
            else:
                ok = _compare(measured, p.op, p.value)
                check |= {"status": "pass" if ok else "fail", "reason": None if ok else f"{measured} is not {p.op} {p.value}"}
            checks.append(check)
    if not checks:
        status: GateStatus = "insufficient"
    elif any(c["status"] == "fail" for c in checks):
        status = "fail"
    elif any(c["status"] == "insufficient" for c in checks):
        status = "insufficient"
    else:
        status = "pass"
    return {"status": status, "checks": checks, "note": None if policies else "no policies: nothing to gate on"}


def build_report(
    labels: list[str], results: list[dict[str, Any]], repetitions: int, policies: list[Policy], *, complete: bool
) -> dict[str, Any]:
    summaries = {label: summarize([r for r in results if r["target"] == label], repetitions) for label in labels}
    comparison = None
    if len(labels) >= 2:
        base = labels[0]
        comparison = {f"{other} vs {base}": paired_difference(summaries[base], summaries[other]) for other in labels[1:]}
    return {"targets": summaries, "comparison": comparison, "gate": gate(summaries, policies, complete=complete)}


def junit(name: str, labels: list[str], results: list[dict[str, Any]], gate_result: dict[str, Any]) -> str:
    """JUnit XML: one suite per target (one test per case and repetition) and one suite for the policies."""
    root = ET.Element("testsuites", name=name)
    for label in labels:
        rows = [r for r in results if r["target"] == label]
        failures = sum(1 for r in rows if not r["passed"] and not r.get("errorCode"))
        errors = sum(1 for r in rows if r.get("errorCode"))
        suite = ET.SubElement(root, "testsuite", name=label, tests=str(len(rows)), failures=str(failures), errors=str(errors))
        for r in sorted(rows, key=lambda x: (x["caseId"], x["repetition"])):
            seconds = sum(float(t.get("latencyMs") or 0) for t in r.get("turns", [])) / 1000
            tc = ET.SubElement(suite, "testcase", classname=label, name=f"{r['caseId']}#{r['repetition']}", time=f"{seconds:.3f}")
            if r.get("errorCode"):
                ET.SubElement(tc, "error", message=f"run failed: {r['errorCode']}")
            elif not r["passed"]:
                failed = [
                    f"turn {t['turn']}: {a['name']}: {a.get('reason') or 'failed'}"
                    for t in r.get("turns", [])
                    for a in t.get("assertions", [])
                    if not a["passed"]
                ]
                ET.SubElement(tc, "failure", message=(failed[0] if failed else "failed")).text = "\n".join(failed)
    checks = gate_result.get("checks", [])
    suite = ET.SubElement(
        root,
        "testsuite",
        name="policies",
        tests=str(len(checks)),
        failures=str(sum(c["status"] == "fail" for c in checks)),
        errors=str(sum(c["status"] == "insufficient" for c in checks)),
    )
    for c in checks:
        tc = ET.SubElement(suite, "testcase", classname="policies", name=f"{c['target']}: {c['metric']} {c['op']} {c['value']}")
        if c["status"] == "fail":
            ET.SubElement(tc, "failure", message=c["reason"] or "failed")
        elif c["status"] == "insufficient":
            ET.SubElement(tc, "error", message=f"insufficient evidence: {c['reason']}")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)
