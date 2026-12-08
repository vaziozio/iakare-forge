"""Planner adjustments (ADR-0015): each change is checked; refused ones are reported, never silently applied."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from iakare_core.harness.validate import validate_document
from iakare_core.ir.models import StackSpec
from iakare_core.planner import wizard
from iakare_core.planner.wizard import SettingChange, TemplateAdjustment, WizardInput, adjust_stack, recommend
from iakare_core.registry.loader import Registry

DOCS = WizardInput(useCase="docs_qa", evaluation=True, priority="quality")


def adj(*settings: tuple[str, str, Any], features: dict[str, bool] | None = None) -> TemplateAdjustment:
    return TemplateAdjustment(
        features=features or {},
        featureReasons={k: f"because {k}" for k in (features or {})},
        settings=[SettingChange(node=n, key=k, value=v, why=f"set {k}") for n, k, v in settings],
    )


def node(stack, node_id: str):
    if isinstance(stack, dict):  # a Candidate carries the stack as a document
        stack = StackSpec.model_validate(stack)
    return next(n for n in stack.nodes if n.id == node_id)


def rejected(report) -> dict[str, str]:
    return {r["target"]: r["reason"] for r in report.rejected}


def test_allowed_settings_are_applied_with_the_documented_default_as_before(registry: Registry) -> None:
    stack, _, _, report = adjust_stack(
        DOCS, "robust", adj(("parser", "maxPages", 80), ("retrieve", "topK", 8), ("model", "temperature", 0.1)), registry, "gemini-x"
    )
    assert node(stack, "parser").config["maxPages"] == 80
    assert node(stack, "retrieve").config["topK"] == 8
    applied = {(a["node"], a["key"]): a for a in report.applied}
    assert applied[("parser", "maxPages")]["before"] == 500  # manifest default, not None
    assert applied[("parser", "maxPages")]["why"] == "set maxPages"
    assert report.by == "gemini-x" and not report.rejected and report.reverted is None
    _, check = validate_document(stack.model_dump(mode="json"), registry)
    assert check.counts["blocker"] == 0


def test_a_change_equal_to_the_template_is_not_reported(registry: Registry) -> None:
    stack, _, _, _ = adjust_stack(DOCS, "robust", adj(), registry, "p")
    top_k = node(stack, "retrieve").config.get("topK")
    _, _, _, report = adjust_stack(DOCS, "robust", adj(("retrieve", "topK", top_k)), registry, "p")
    assert report.applied == [] and report.rejected == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (("retrieve", "aclRequired", False), "not adjustable"),
        (("model", "modelId", "gpt-made-up"), "not adjustable"),
        (("nope", "topK", 3), "no node"),
        (("retrieve", "topK", -1), "invalid value"),
        (("retrieve", "topK", "eight"), "invalid value"),
        (("out", "requireCitations", False), "turning off a protection"),
        (("guard", "redactPii", False), None),  # off in this template: setting it False is a no-op, not a relaxation
        (("chunk", "overlap", 600), "overlap must be smaller"),
        (("gate", "metric", "bleu"), "do not compute"),
        (("gate", "minScore", 7), None),  # schema or range: refused either way
        (("eval", "metrics", ["latency"]), "keep it in the metrics"),
    ],
)
def test_disallowed_settings_are_refused_with_a_reason(registry: Registry, change, reason) -> None:
    stack, _, _, report = adjust_stack(DOCS, "robust", adj(change), registry, "p")
    target = f"{change[0]}.{change[1]}"
    if change == ("guard", "redactPii", False):
        assert target not in rejected(report)
        assert node(stack, "guard").config.get("redactPii") in (None, False)
        return
    assert target in rejected(report), report
    if reason:
        assert reason in rejected(report)[target]
    assert target not in {f"{a['node']}.{a['key']}" for a in report.applied}


def test_protections_switched_on_by_the_template_cannot_be_switched_off(registry: Registry) -> None:
    confidential = WizardInput(useCase="docs_qa", dataSensitivity="confidential", evaluation=True)
    stack, _, _, _ = adjust_stack(confidential, "robust", adj(), registry, "p")
    assert node(stack, "guard").config.get("redactPii") is True
    _, _, _, report = adjust_stack(confidential, "robust", adj(("guard", "redactPii", False)), registry, "p")
    assert "turning off a protection" in rejected(report)["guard.redactPii"]


def test_features_can_add_guardrails_and_memory_off_but_never_remove_guardrails(registry: Registry) -> None:
    stack, _, _, report = adjust_stack(DOCS, "lean", adj(features={"inputGuard": True, "memory": False}), registry, "p")
    ids = {n.id for n in stack.nodes}
    assert "guard" in ids and "memory" not in ids
    assert {f["feature"]: f["on"] for f in report.features} == {"inputGuard": True, "memory": False}
    assert report.features[0]["why"] == "because inputGuard"

    _, _, _, report = adjust_stack(DOCS, "robust", adj(features={"outputGuard": False}), registry, "p")
    assert "removing a guardrail" in rejected(report)["outputGuard"]


def test_release_gate_needs_evaluation(registry: Registry) -> None:
    no_eval = WizardInput(useCase="docs_qa", evaluation=False)
    stack, _, _, report = adjust_stack(no_eval, "balanced", adj(features={"releaseGate": True}), registry, "p")
    assert "needs quality monitoring" in rejected(report)["releaseGate"]
    assert "gate" not in {n.id for n in stack.nodes}

    stack, _, _, report = adjust_stack(DOCS, "balanced", adj(features={"releaseGate": True}), registry, "p")
    assert {"gate", "ci", "dataset"} <= {n.id for n in stack.nodes}
    assert report.features == [{"feature": "releaseGate", "on": True, "why": "because releaseGate"}]


def test_turning_evaluation_off_also_removes_the_release_gate(registry: Registry) -> None:
    stack, _, _, report = adjust_stack(DOCS, "robust", adj(features={"evaluation": False}), registry, "p")
    assert not {"eval", "gate", "ci"} & {n.id for n in stack.nodes}
    assert {f["feature"]: f["on"] for f in report.features} == {"evaluation": False, "releaseGate": False}


def test_sample_rate_change_updates_the_rationale(registry: Registry) -> None:
    _, notes, _, report = adjust_stack(DOCS, "robust", adj(("eval", "sampleRate", 0.5)), registry, "p")
    assert report.applied[0]["before"] == 0.2
    assert any(r.startswith("50% of real requests") for r in notes["rationale"])


def test_an_adjusted_design_that_fails_validation_is_reverted(registry: Registry, monkeypatch) -> None:
    plain = recommend(DOCS, registry).candidates[2].stack
    monkeypatch.setattr(wizard, "validate_stack", lambda *_: SimpleNamespace(counts={"blocker": 1}))
    stack, _, _, report = adjust_stack(DOCS, "robust", adj(("parser", "maxPages", 80)), registry, "p")
    assert report.reverted and report.applied == [] and report.features == []
    assert node(stack, "parser").config == node(plain, "parser").config


def test_recommend_applies_adjustments_only_to_the_named_templates(registry: Registry) -> None:
    rec = recommend(DOCS, registry, adjustments={"robust": adj(("parser", "maxPages", 80))}, adjusted_by="gemini-x")
    by_id = {c.id: c for c in rec.candidates}
    assert by_id["lean"].adjustments is None and by_id["balanced"].adjustments is None
    robust = by_id["robust"]
    assert robust.adjustments is not None and robust.adjustments.by == "gemini-x"
    assert node(robust.stack, "parser").config["maxPages"] == 80
    assert robust.validation.blockers == 0


def test_adjustment_contract_is_closed() -> None:
    with pytest.raises(ValueError):
        TemplateAdjustment.model_validate({"features": {"shell": True}})
    with pytest.raises(ValueError):
        TemplateAdjustment.model_validate({"settings": [{"node": "x", "key": "y", "value": 1, "why": "", "run": "rm"}] * 13})
