"""Planner sampling, per-provider temperature, and the in-memory cache, single-flight and limits (ADR-0016)."""

from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest

from iakare_runtime import planner
from iakare_runtime.errors import ErrorCode, RuntimeFailure
from iakare_runtime.planner import PlannerGate, PlannerRun, planner_temperature
from tests.unit.test_wizard_assist import Script, valid


@pytest.mark.parametrize(
    ("kind", "model", "temperature"),
    [
        ("gemini", "gemini-3.5-flash-lite", 0.0),
        ("gemini", "gemini-3.6-flash", None),
        ("gemini", "gemini-4-pro", None),
        ("anthropic", "claude-x", None),
        ("openai", "gpt-x", None),
        ("openai-compatible", "qwen3:1.7b", 0.0),
    ],
)
def test_temperature_is_only_sent_where_the_provider_honours_it(kind, model, temperature) -> None:
    value, note = planner_temperature(kind, model)
    assert value == temperature and note


def test_samples_run_and_vote() -> None:
    model = Script(json.dumps(valid()))
    run = asyncio.run(planner.interpret(model, "m", "Customers ask about orders.", samples=3, temperature=0.0))  # type: ignore[arg-type]
    assert run.source == "llm" and run.samples_valid == 3 and len(model.requests) == 3
    assert all(r.temperature == 0.0 for r in model.requests)
    assert run.consensus is not None and run.consensus.samples == 3
    assert run.input_tokens == 300


def test_a_transient_failure_is_retried_once_per_sample() -> None:
    # Replies in request order: the first request fails with 503, its retry and the other samples succeed.
    model = Script(RuntimeFailure(ErrorCode.unavailable, "gemini: provider unavailable (503)"), json.dumps(valid()))
    run = asyncio.run(planner.interpret(model, "m", "Customers ask about orders.", samples=3, retry_delay_s=0))  # type: ignore[arg-type]
    assert run.samples_valid == 3 and run.retries == 1 and run.sample_failures == []
    assert len(model.requests) == 4


def test_samples_failing_twice_drop_out_of_the_vote() -> None:
    unavailable = RuntimeFailure(ErrorCode.unavailable, "gemini: provider unavailable (503)")
    # Requests 1-3 are the first tries (one valid), 4-5 the two retries (both fail again).
    model = Script(json.dumps(valid()), unavailable, unavailable, unavailable, unavailable)
    run = asyncio.run(planner.interpret(model, "m", "Customers ask about orders.", samples=3, retry_delay_s=0))  # type: ignore[arg-type]
    assert run.source == "llm" and run.samples_valid == 1 and run.retries == 2
    assert len(run.sample_failures) == 2 and "503" in run.sample_failures[0]
    # One valid sample: answers kept, no tailoring.
    assert all(t.adjust is None for t in run.proposal.suggestedTemplates)


def test_invalid_replies_are_not_retried_as_transient() -> None:
    model = Script("not json")
    run = asyncio.run(planner.interpret(model, "m", "Customers ask about orders.", samples=1, retry_delay_s=0))  # type: ignore[arg-type]
    assert run.source == "rules" and run.retries == 0 and len(model.requests) == 2  # one repair, no retry


def test_all_samples_failing_falls_back_to_rules_with_the_reason() -> None:
    model = Script(RuntimeFailure(ErrorCode.rate_limited, "gemini: rate limited or quota exhausted (429)"))
    run = asyncio.run(planner.interpret(model, "m", "Customers ask about orders.", samples=3, retry_delay_s=0))  # type: ignore[arg-type]
    assert run.retries == 3 and len(model.requests) == 6
    assert run.source == "rules" and "429" in (run.fallback_reason or "")


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.day = date(2026, 12, 8)


def gate(clock: Clock, **kw: int) -> PlannerGate:
    return PlannerGate(clock=lambda: clock.t, today=lambda: clock.day, **kw)


def llm_run(tokens: int = 100) -> PlannerRun:
    from iakare_core.planner import assist

    return PlannerRun(assist.interpret_rules("x"), "llm", "m", input_tokens=tokens, output_tokens=0)


def test_cache_reuses_a_successful_interpretation_until_it_expires() -> None:
    clock, calls = Clock(), []

    async def call() -> PlannerRun:
        calls.append(1)
        return llm_run()

    g = gate(clock, ttl_s=60)

    async def go() -> list[str]:
        out = [(await g.run("k", call))[1], (await g.run("k", call))[1]]
        out.append((await g.run("k", call, refresh=True))[1])
        clock.t += 61
        out.append((await g.run("k", call))[1])
        return out

    assert asyncio.run(go()) == ["call", "cache", "call", "call"]
    assert len(calls) == 3


def test_rule_fallbacks_are_not_cached() -> None:
    from iakare_core.planner import assist

    g = gate(Clock())

    async def call() -> PlannerRun:
        return PlannerRun(assist.interpret_rules("x"), "rules", "m", fallback_reason="503")

    async def go() -> list[str]:
        return [(await g.run("k", call))[1], (await g.run("k", call))[1]]

    assert asyncio.run(go()) == ["call", "call"]


def test_identical_requests_in_progress_share_one_call() -> None:
    g, calls = gate(Clock()), []

    async def call() -> PlannerRun:
        calls.append(1)
        await asyncio.sleep(0.01)
        return llm_run()

    async def go() -> list[str]:
        results = await asyncio.gather(g.run("k", call), g.run("k", call), g.run("k", call))
        return sorted(how for _, how in results)

    assert asyncio.run(go()) == ["call", "shared", "shared"]
    assert len(calls) == 1


def test_a_failing_call_reaches_everyone_waiting_and_is_not_cached() -> None:
    g = gate(Clock())

    async def call() -> PlannerRun:
        await asyncio.sleep(0.01)
        raise RuntimeError("boom")

    async def go() -> list[str]:
        results = await asyncio.gather(g.run("k", call), g.run("k", call), return_exceptions=True)
        return [type(r).__name__ for r in results]

    assert asyncio.run(go()) == ["RuntimeError", "RuntimeError"]
    assert g.cached("k") is None


def test_calls_per_minute_limit() -> None:
    clock = Clock()
    g = gate(clock, calls_per_minute=2)

    async def call() -> PlannerRun:
        return llm_run(0)

    async def go() -> None:
        await g.run("a", call)
        await g.run("b", call)

    asyncio.run(go())
    assert "2 interpretations per minute" in (g.refusal() or "")
    clock.t += 60
    assert g.refusal() is None


def test_daily_token_limit_resets_at_the_utc_day() -> None:
    clock = Clock()
    g = gate(clock, daily_tokens=150)

    async def call() -> PlannerRun:
        return llm_run(200)

    asyncio.run(g.run("a", call))
    assert "150 provider-reported tokens today" in (g.refusal() or "")
    assert g.usage()["tokensToday"] == 200
    clock.day = date(2026, 12, 9)
    assert g.refusal() is None and g.usage()["tokensToday"] == 0


def test_cache_is_bounded() -> None:
    g = gate(Clock(), max_entries=2)

    async def call() -> PlannerRun:
        return llm_run(0)

    async def go() -> None:
        for k in "abc":
            await g.run(k, call)

    asyncio.run(go())
    assert g.cached("a") is None and g.cached("c") is not None
