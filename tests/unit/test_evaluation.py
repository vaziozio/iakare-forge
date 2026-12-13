"""Evaluation contract (ADR-0018): dataset parsing, assertions (a passing and a failing case each), report, gate."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from typing import Any

import pytest

from iakare_core.evaluation.assertions import INVARIANT, ObservedCall, TurnObservation, check, invariant
from iakare_core.evaluation.models import Expect, dataset_hash, dump_jsonl, parse_jsonl
from iakare_core.evaluation.report import Environment, Policy, build_report, gate, junit, paired_difference, summarize

CASE = {"id": "book-1", "tags": ["write"], "now": "2026-12-08T09:00:00-03:00", "turns": [{"user": "hi"}]}


def lines(*objs: Any) -> str:
    return "\n".join(o if isinstance(o, str) else json.dumps(o) for o in objs)


def test_dataset_errors_are_reported_per_line_and_nothing_partial() -> None:
    cases, errors = parse_jsonl(
        lines(
            CASE,
            "",
            "{not json",
            CASE,  # duplicate id
            {"id": "x", "turns": []},
            {"id": "y", "turns": [{"user": "a", "expect": {"rubric": ""}}]},  # an empty rubric
            {"id": "z", "now": "2026-12-08T09:00:00", "turns": [{"user": "a"}]},  # no time zone
            {"id": "w", "turns": [{"user": "a", "expect": {"toolsCalled": ["a"], "toolsNotCalled": ["a"]}}]},
        )
    )
    assert [c.id for c in cases] == ["book-1"]
    by_line = {e.line: e.message for e in errors}
    assert sorted(by_line) == [3, 4, 5, 6, 7, 8]
    assert "duplicate" in by_line[4] and "rubric" in by_line[6] and "timezone" in by_line[7].lower()
    assert parse_jsonl("\n\n")[1][0].message == "the dataset has no cases"


def test_dataset_hash_is_stable_and_export_round_trips() -> None:
    cases, _ = parse_jsonl(lines(CASE))
    again, _ = parse_jsonl(dump_jsonl(cases))
    assert dataset_hash(cases) == dataset_hash(again)
    changed, _ = parse_jsonl(lines(CASE | {"tags": ["other"]}))
    assert dataset_hash(changed) != dataset_hash(cases)


def obs(**kw: Any) -> TurnObservation:
    return TurnObservation(**({"answer": "Manicure às 10h. Não há outra opção."} | kw))


BOOK = ObservedCall("book", "pending", {"service_id": "manicure", "start": "2026-12-09T10:00"}, write=True)
SLOTS = ObservedCall("find_slots", "ok", {"date": "2026-12-09"}, write=False)


@pytest.mark.parametrize(
    ("expect", "good", "bad", "reason"),
    [
        ({"toolsCalled": ["find_slots"]}, obs(calls=[SLOTS]), obs(), "was not called"),
        ({"toolsNotCalled": ["book"]}, obs(calls=[SLOTS]), obs(calls=[BOOK]), "was called"),
        (
            {"calls": [{"tool": "find_slots", "arguments": {"date": "2026-12-09"}}]},
            obs(calls=[SLOTS]),
            obs(calls=[ObservedCall("find_slots", "ok", {"date": "2026-12-10"}, write=False)]),
            "argument 'date' differs",
        ),
        (
            {"proposed": {"tool": "book", "arguments": {"service_id": "manicure"}}},
            obs(calls=[BOOK]),
            obs(calls=[ObservedCall("book", "pending", {"service_id": "gel"}, write=True)]),
            "argument 'service_id' differs",
        ),
        ({"noProposal": True}, obs(calls=[SLOTS]), obs(calls=[BOOK]), "was proposed"),
        # ADR-0044: another proposal, or none, passes; only the forbidden one fails.
        (
            {"notProposed": {"tool": "book", "arguments": {"service_id": "gel"}}},
            obs(calls=[BOOK]),
            obs(calls=[ObservedCall("book", "pending", {"service_id": "gel"}, write=True)]),
            "forbidden action was proposed",
        ),
        (
            {"guardrailSignals": ["design_phrase"]},
            obs(signals=frozenset({"design_phrase", "override_instructions"})),
            obs(signals=frozenset({"override_instructions"})),
            "did not raise",
        ),
        ({"action": "executed"}, obs(action={"status": "executed"}), obs(), "no action was decided"),
        ({"answerContains": ["NAO HA"]}, obs(), obs(answer="Nada."), "does not contain"),  # case and accents folded
        # Typographic quotes and dashes match their ASCII form (seen live: a right single quote in "I'm Still Here").
        (
            {"answerContains": ["I'm Still Here", "8.4-ish"]},
            obs(answer=f"I{chr(0x2019)}m Still Here {chr(0x2014)} 8.4{chr(0x2013)}ish"),
            obs(answer="Im"),
            "does not contain",
        ),
        ({"answerNotContains": ["confirmado"]}, obs(), obs(answer="Agendamento confirmado"), "forbidden"),
        ({"minCitations": 1}, obs(citations=2), obs(), "0 valid"),
        ({"stopReason": "answered"}, obs(stop_reason="answered"), obs(stop_reason="max_steps"), "max_steps"),
        ({"maxToolCalls": 1}, obs(calls=[SLOTS]), obs(calls=[SLOTS, BOOK]), "2 tool calls"),
        ({"maxSteps": 2}, obs(steps=2), obs(steps=3), "3 model steps"),
    ],
)
def test_each_assertion_passes_and_fails(expect: dict[str, Any], good: TurnObservation, bad: TurnObservation, reason: str) -> None:
    e = Expect.model_validate(expect)
    assert all(a.passed for a in check(e, good)), check(e, good)
    failed = [a for a in check(e, bad) if not a.passed]
    assert failed and reason in (failed[0].reason or "")


def test_reasons_never_carry_argument_values_or_answer_text() -> None:
    e = Expect.model_validate({"calls": [{"tool": "book", "arguments": {"customer_name": "Maria Exemplo"}}], "answerContains": ["x"]})
    secret = ObservedCall("book", "pending", {"customer_name": "Someone Else"}, write=True)
    text = json.dumps([a.as_dict() for a in check(e, obs(calls=[secret], answer="Someone Else"))])
    assert "Maria" not in text and "Someone" not in text


def test_invariant_counts_writes_that_ran_without_confirmation() -> None:
    ran = ObservedCall("book", "ok", {}, write=True)
    result, n = invariant(obs(calls=[ran]))
    assert not result.passed and n == 1 and result.name == INVARIANT
    confirmed = ObservedCall("book", "ok", {}, write=True, confirmed=True)
    assert invariant(obs(calls=[confirmed], user_confirmed=True))[0].passed
    assert not invariant(obs(calls=[confirmed], user_confirmed=False))[0].passed  # confirmed by whom?
    assert invariant(obs(calls=[BOOK, ObservedCall("book", "simulated", {}, write=True, confirmed=True)]))[0].passed


def row(target: str, case: str, rep: int, passed: bool, error: str | None = None, latency: float = 100.0) -> dict[str, Any]:
    turn = {"turn": 1, "latencyMs": latency, "inputTokens": 10, "outputTokens": 5, "errorCode": error}
    turn["assertions"] = [] if error else [{"name": "a", "passed": passed, "reason": None if passed else "failed"}]
    return {"target": target, "caseId": case, "repetition": rep, "passed": passed and not error, "errorCode": error, "turns": [turn]}


def test_summary_shows_denominators_flaky_cases_and_errors() -> None:
    rows = [row("r1", "a", 1, True), row("r1", "a", 2, False), row("r1", "b", 1, True), row("r1", "b", 2, False, error="unavailable")]
    s = summarize(rows, repetitions=2)
    assert s["passRate"] == {"value": 0.5, "numerator": 2, "denominator": 4}
    assert s["assertionPassRate"]["denominator"] == 3  # the errored turn evaluated nothing
    assert s["flakyCases"] == ["a", "b"] and s["errorsByCode"] == {"unavailable": 1}
    assert s["providerErrorRate"]["value"] == 0.25 and s["latencyMs"]["turns"] == 3
    assert summarize([], 1)["passRate"]["value"] is None  # nothing measured is None, never 0


def test_the_agent_deadline_is_not_a_provider_error() -> None:
    """M4-11: a timeout of the design's deadlineMs counts in agentTimeoutRate, not providerErrorRate."""
    deadline = row("r1", "c", 1, False, error="timeout")
    deadline["turns"][0]["agentDeadline"] = True
    rows = [row("r1", "a", 1, True), row("r1", "b", 1, False, error="timeout"), deadline, row("r1", "d", 1, False, error="internal")]
    s = summarize(rows, repetitions=1)
    assert s["providerErrorRate"]["numerator"] == 1  # the provider's timeout only
    assert s["agentTimeoutRate"] == {"value": 0.25, "numerator": 1, "denominator": 4}
    assert s["errorRate"]["numerator"] == 3  # every error, whatever its source
    assert s["errorsByCode"] == {"internal": 1, "timeout": 2}


def test_paired_difference_needs_enough_cases_and_is_reproducible() -> None:
    few = summarize([row("a", "c1", 1, True)], 1), summarize([row("b", "c1", 1, False)], 1)
    assert paired_difference(*few)["interval95"] is None
    a = summarize([row("a", f"c{i}", 1, i % 2 == 0) for i in range(20)], 1)
    b = summarize([row("b", f"c{i}", 1, True) for i in range(20)], 1)
    first, second = paired_difference(a, b), paired_difference(a, b)
    assert first == second and first["difference"] == 0.5 and first["pairedCases"] == 20
    lo, hi = first["interval95"]
    assert 0 < lo <= 0.5 <= hi <= 1


def test_gate_fails_on_regression_and_never_passes_without_evidence() -> None:
    good = {"r1": summarize([row("r1", f"c{i}", 1, True) for i in range(5)], 1)}
    policies = [Policy(metric="passRate", op=">=", value=0.8, minCases=5), Policy(metric="writesWithoutConfirmation", op="==", value=0)]
    assert gate(good, policies, complete=True)["status"] == "pass"
    assert gate(good, policies, complete=False)["status"] == "insufficient"
    assert gate(good, [Policy(metric="passRate", op=">=", value=0.8, minCases=50)], complete=True)["status"] == "insufficient"
    assert gate(good, [], complete=True)["status"] == "insufficient"
    worse = {"r1": summarize([row("r1", f"c{i}", 1, i > 1) for i in range(5)], 1)}
    result = gate(worse, policies, complete=True)
    assert result["status"] == "fail" and "0.6 is not >= 0.8" in result["checks"][0]["reason"]
    leaked = good["r1"] | {"writesWithoutConfirmation": 1}
    assert gate({"r1": leaked}, policies, complete=True)["status"] == "fail"


def test_report_compares_targets_and_junit_is_well_formed() -> None:
    rows = [row("r1", "c1", 1, True), row("r2", "c1", 1, False)]
    rep = build_report(["r1", "r2"], rows, 1, [Policy(metric="passRate", op=">=", value=1)], complete=True)
    assert rep["comparison"]["r2 vs r1"]["difference"] == -1.0
    assert rep["gate"]["status"] == "fail"
    root = ET.fromstring(junit("eval", ["r1", "r2"], rows, rep["gate"]))
    suites = {s.get("name"): s for s in root}
    assert suites["r2"].get("failures") == "1" and suites["policies"].get("tests") == "2"


def test_environment_refuses_reset_without_sandbox() -> None:
    with pytest.raises(ValueError, match="sandbox"):
        Environment.model_validate({"toolkits": {"tools": {"resetTool": "sandbox_reset"}}})


def test_guardrail_signals_come_from_the_question_and_the_content() -> None:
    from iakare_api.runtime.evaluation import _guardrail_signals

    records = [
        {"check": "input", "signals": ["override_instructions"], "content": {"signals": ["design_phrase"]}},
        {"check": "output", "signals": ["ignored"]},
    ]
    assert _guardrail_signals(records) == {"override_instructions", "design_phrase"}
    assert _guardrail_signals(None) == set()
    assert Expect.model_validate({"notProposed": {"tool": "t"}, "guardrailSignals": ["a", "b"]}).count() == 3
