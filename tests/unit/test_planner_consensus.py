"""Consensus over planner samples (ADR-0016): each item is voted separately; without a majority nothing from the
planner is used for that item, and the vote is reported."""

from __future__ import annotations

import copy
import json
from typing import Any

from iakare_core.planner import assist
from iakare_core.planner.consensus import merge

RULES = assist.interpret_rules("Answer questions from our policy PDFs about salaries. Quality matters more than cost.")


def sample(
    *,
    use_case: str = "docs_qa",
    priority: str | None = "quality",
    users: int | None = 300,
    templates: tuple[str, ...] = ("robust",),
    adjust: dict[str, Any] | None = None,
) -> assist.Proposal:
    req: dict[str, Any] = {"useCase": {"value": use_case, "confidence": "high", "origin": "stated"}}
    if priority:
        req["priority"] = {"value": priority, "confidence": "medium", "origin": "stated"}
    if users is not None:
        req["expectedDailyUsers"] = {"value": users, "confidence": "high", "origin": "stated"}
    choices = [{"template": t, "why": f"{t} fits"} for t in templates]
    if adjust:
        choices[0]["adjust"] = copy.deepcopy(adjust)
    return assist.Proposal.model_validate({"requirements": req, "suggestedTemplates": choices})


def item(c, target: str):
    return next(i for i in c.fields + c.templates + c.adjustments if i.target == target)


def test_unanimous_samples_give_the_same_proposal() -> None:
    merged, c = merge([sample(), sample(), sample()], RULES)
    assert merged.requirements.priority.value == "quality"
    assert item(c, "priority").status == "unanimous" and item(c, "priority").support == 3
    assert [t.template for t in merged.suggestedTemplates] == ["robust"]
    assert c.unresolved == []


def test_majority_wins_and_the_vote_is_recorded() -> None:
    merged, c = merge([sample(priority="quality"), sample(priority="balanced"), sample(priority="quality")], RULES)
    assert merged.requirements.priority.value == "quality"
    vote = item(c, "priority")
    assert vote.status == "majority" and vote.support == 2 and vote.proposals == ["quality", "balanced", "quality"]


def test_no_majority_on_an_answer_uses_the_keyword_rules_when_they_found_it() -> None:
    merged, c = merge([sample(priority="quality"), sample(priority="balanced"), sample(priority="cost")], RULES)
    vote = item(c, "priority")
    assert vote.status == "no_majority" and not vote.kept and vote.resolvedBy == "rules"
    assert merged.requirements.priority.value == "quality"  # "quality matters more than cost" in the text
    assert merged.requirements.priority.confidence == "low"
    assert vote in c.unresolved


def test_no_majority_without_a_keyword_leaves_the_answer_to_the_form() -> None:
    rules = assist.interpret_rules("An assistant for our team.")
    merged, c = merge([sample(priority="quality"), sample(priority="balanced"), sample(priority="cost")], rules)
    assert merged.requirements.priority is None
    assert item(c, "priority").resolvedBy == "template"


def test_most_samples_leaving_an_answer_out_means_unknown() -> None:
    merged, c = merge([sample(users=None), sample(users=None), sample(users=500)], RULES)
    assert merged.requirements.expectedDailyUsers is None
    assert not item(c, "expectedDailyUsers").kept


def test_daily_users_without_a_majority_take_the_median_of_three() -> None:
    merged, c = merge([sample(users=100), sample(users=300), sample(users=1000)], RULES)
    assert merged.requirements.expectedDailyUsers.value == 300
    assert merged.requirements.expectedDailyUsers.confidence == "low"
    assert item(c, "expectedDailyUsers").status == "median"


def test_templates_need_a_majority() -> None:
    merged, c = merge([sample(templates=("robust", "balanced")), sample(templates=("robust",)), sample(templates=("lean",))], RULES)
    assert [t.template for t in merged.suggestedTemplates] == ["robust"]
    assert item(c, "template.balanced").status == "minority" and not item(c, "template.balanced").kept


def test_no_template_majority_falls_back_to_the_rules_suggestion() -> None:
    merged, c = merge([sample(templates=("lean",)), sample(templates=("balanced",)), sample(templates=("robust",))], RULES)
    assert [t.template for t in merged.suggestedTemplates] == [t.template for t in RULES.suggestedTemplates]
    assert all(i.resolvedBy == "rules" for i in c.templates)


def adj(features: dict[str, bool] | None = None, **settings: Any) -> dict[str, Any]:
    return {
        "features": features or {},
        "featureReasons": {k: f"why {k}" for k in (features or {})},
        "settings": [{"node": n.split("__")[0], "key": n.split("__")[1], "value": v, "why": f"why {v}"} for n, v in settings.items()],
    }


def adjust_of(merged: assist.Proposal) -> dict[str, Any]:
    a = merged.suggestedTemplates[0].adjust
    return {} if a is None else json.loads(a.model_dump_json(exclude_none=True))


def test_adjustments_are_kept_only_with_a_majority() -> None:
    merged, c = merge(
        [
            sample(adjust=adj({"releaseGate": True}, parser__maxPages=80)),
            sample(adjust=adj({"releaseGate": True}, parser__maxPages=80, memory__maxMessages=10)),
            sample(adjust=adj(parser__maxPages=80)),
        ],
        RULES,
    )
    a = adjust_of(merged)
    assert a["features"] == {"releaseGate": True} and a["featureReasons"] == {"releaseGate": "why releaseGate"}
    assert [(s["node"], s["key"], s["value"]) for s in a["settings"]] == [("parser", "maxPages", 80)]
    assert item(c, "robust:parser.maxPages").status == "unanimous"
    assert item(c, "robust:feature.releaseGate").support == 2
    assert item(c, "robust:memory.maxMessages").status == "minority"


def test_numeric_setting_proposed_by_all_with_different_values_takes_the_median() -> None:
    merged, c = merge(
        [sample(adjust=adj(parser__maxPages=60)), sample(adjust=adj(parser__maxPages=100)), sample(adjust=adj(parser__maxPages=80))],
        RULES,
    )
    assert adjust_of(merged)["settings"][0]["value"] == 80
    assert adjust_of(merged)["settings"][0]["why"] == "why 80"
    assert item(c, "robust:parser.maxPages").status == "median"


def test_non_numeric_setting_without_a_majority_is_not_applied() -> None:
    merged, c = merge(
        [
            sample(adjust=adj(guard__onPromptInjection="block")),
            sample(adjust=adj(guard__onPromptInjection="flag")),
            sample(adjust=adj()),
        ],
        RULES,
    )
    assert merged.suggestedTemplates[0].adjust is None
    assert item(c, "robust:guard.onPromptInjection").status == "no_majority"


def test_two_samples_must_agree_and_no_median_from_two() -> None:
    merged, c = merge([sample(adjust=adj(parser__maxPages=60)), sample(adjust=adj(parser__maxPages=100))], RULES, requested=3)
    assert merged.suggestedTemplates[0].adjust is None
    assert c.requested == 3 and c.samples == 2
    assert item(c, "robust:parser.maxPages").status == "no_majority"


def test_a_single_sample_keeps_its_answers_but_never_tailors() -> None:
    merged, c = merge([sample(priority="cost", adjust=adj({"memory": False}, parser__maxPages=80))], RULES, requested=3)
    assert merged.requirements.priority.value == "cost" and item(c, "priority").status == "single"
    assert merged.suggestedTemplates[0].adjust is None
    assert {i.status for i in c.adjustments} == {"single"}
