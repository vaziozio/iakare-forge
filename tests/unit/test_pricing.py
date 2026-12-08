"""Estimated cost from the dated price table (ADR-0022): sources, tiers, validity windows and unknowns."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from iakare_core import pricing
from iakare_core.evaluation.report import summarize

OFFICIAL = ("https://developers.openai.com/", "https://aistudio.google.com/", "https://platform.claude.com/")
DAY = datetime(2026, 12, 8, 12, tzinfo=UTC)


def test_every_price_has_an_official_source_and_a_date() -> None:
    t = pricing.table()
    assert t.version == "2026-12-08" and t.currency == "USD"
    assert t.prices
    for p in t.prices:
        assert p.source.startswith(OFFICIAL), p
        assert p.verified_on == "2026-12-08", p
        assert p.base.input > 0 and (p.kind == "embedding" or p.base.output > 0), p
    keys = [(p.provider, p.model, p.valid_from, p.valid_until) for p in t.prices]
    assert len(keys) == len(set(keys))


def test_a_call_is_priced_per_million_tokens_with_the_tier_of_its_prompt() -> None:
    short = pricing.call_cost("openai", "gpt-6-luna", 100_000, 100_000, DAY)
    assert short.usd == pytest.approx(0.010 + 0.050) and short.note == "2026-12-08"
    assert pricing.call_cost("openai", "gpt-6-luna", 1_000_000, 1_000_000, DAY).usd == pytest.approx(0.20 + 0.75)
    long = pricing.call_cost("openai", "gpt-6-luna", 272_001, 0, DAY)  # over 272K input tokens: long-context prices
    assert long.usd == pytest.approx(272_001 * 0.20 / 1_000_000)
    edge = pricing.call_cost("openai", "gpt-6-luna", 272_000, 0, DAY)
    assert edge.usd == pytest.approx(272_000 * 0.10 / 1_000_000)
    haiku = pricing.call_cost("anthropic", "claude-haiku-5-5", 100_001, 1000, DAY)
    assert haiku.usd == pytest.approx((100_001 * 0.50 + 1000 * 2.50) / 1_000_000)
    assert pricing.call_cost("gemini", "models/gemini-3.5-flash-lite", 1000, 100, DAY).usd == pytest.approx(
        (1000 * 0.30 + 100 * 2.50) / 1_000_000
    )


def test_prices_follow_their_validity_window() -> None:
    before = pricing.call_cost("gemini", "gemini-3.8-flash", 1_000_000, 0, datetime(2026, 12, 31, 23, tzinfo=UTC))
    after = pricing.call_cost("gemini", "gemini-3.8-flash", 1_000_000, 0, datetime(2027, 1, 1, 0, 30, tzinfo=UTC))
    assert before.usd == pytest.approx(0.75) and after.usd == pytest.approx(1.50)


def test_unknown_models_and_missing_tokens_have_no_estimate_and_say_why() -> None:
    assert pricing.call_cost("openai-compatible", "qwen3:4b", 10, 10, DAY).usd is None
    nope = pricing.call_cost("openai", "gpt-unknown", 10, 10, DAY)
    assert nope.usd is None and nope.note == "no price for openai/gpt-unknown in table 2026-12-08"
    assert pricing.call_cost("gemini", "gemini-3.5-flash-lite", None, 10, DAY).note.startswith("tokens not reported")
    assert pricing.call_cost("openai", "text-embedding-3-small", 10, 0, DAY).usd is None  # embeddings are not chat calls


def test_a_run_total_is_all_or_nothing() -> None:
    spans = [
        {"name": "embed.query", "attributes": {}},
        {"name": "model.generate", "attributes": {"model": "gpt-6-luna", "inputTokens": 1000, "outputTokens": 100}},
        {"name": "model.generate", "attributes": {"model": "gpt-6-luna", "inputTokens": 2000, "outputTokens": 50}},
    ]
    est = pricing.run_cost("openai", spans, DAY)
    assert est.usd == pytest.approx((3000 * 0.10 + 150 * 0.50) / 1_000_000) and est.calls == 2
    spans[2]["attributes"]["outputTokens"] = None
    partial = pricing.run_cost("openai", spans, DAY)
    assert partial.usd is None and "tokens not reported" in partial.note
    assert pricing.run_cost("openai", [{"name": "guardrail.input"}], DAY).usd == 0.0  # blocked: no model call
    out = est.out()
    assert out["estimated"] is True and out["prices"] == "2026-12-08" and "embeddings" in out["notIncluded"]


def test_the_report_sums_model_and_judge_cost_only_when_all_are_estimated() -> None:
    def turn(cost: float | None, judge: float | None) -> dict[str, object]:
        return {
            "costUsd": cost,
            "costNote": "2026-12-08" if cost is not None else "no price for openai/x in table 2026-12-08",
            "judged": [{"metric": "faithfulness", "status": "evaluated", "score": 1.0, "costUsd": judge}],
            "assertions": [],
        }

    results = [
        {"caseId": "a", "passed": True, "turns": [turn(0.001, 0.0002)]},
        {"caseId": "b", "passed": True, "turns": [turn(0.003, 0.0004)]},
    ]
    cost = summarize(results, 1)["cost"]
    assert cost["modelUsd"] == pytest.approx(0.004) and cost["judgeUsd"] == pytest.approx(0.0006)
    assert cost["usd"] == pytest.approx(0.0046) and cost["perCaseUsd"] == pytest.approx(0.0023)
    assert cost["prices"] == ["2026-12-08"] and cost["turnsWithoutEstimate"] == 0

    results.append({"caseId": "c", "passed": False, "turns": [turn(None, 0.0001)]})
    cost = summarize(results, 1)["cost"]
    assert cost["usd"] is None and cost["modelUsd"] is None and cost["judgeUsd"] == pytest.approx(0.0007)
    assert cost["turnsWithoutEstimate"] == 1 and cost["reason"].startswith("no price for openai/x")
