from __future__ import annotations

import itertools

import pytest

from iakare_core.harness.validate import validate_document
from iakare_core.ir.canonical import semantic_hash
from iakare_core.ir.models import StackSpec
from iakare_core.planner.wizard import WizardInput, build_stack, recommend
from iakare_core.registry.loader import Registry
from iakare_core.security.secrets import find_inline_secrets

USE_CASES = ["chat", "docs_qa", "support_agent"]
PROVIDERS = ["gemini", "openai", "anthropic", "self_hosted"]
PRIORITIES = ["cost", "balanced", "quality"]


@pytest.mark.parametrize(("use_case", "provider", "priority"), list(itertools.product(USE_CASES, PROVIDERS, PRIORITIES)))
def test_every_candidate_is_valid_and_secret_free(registry: Registry, use_case, provider, priority) -> None:
    rec = recommend(WizardInput(useCase=use_case, modelProvider=provider, priority=priority), registry)
    assert [c.id for c in rec.candidates] == ["lean", "balanced", "robust"]
    assert sum(c.recommended for c in rec.candidates) == 1
    for cand in rec.candidates:
        assert cand.validation.blockers == 0
        assert not list(find_inline_secrets(cand.stack))
        # Round-trips through the same document path the API uses.
        _, report = validate_document(cand.stack, registry)
        assert report.counts["blocker"] == 0
        assert cand.dataLeavesNetwork is (provider != "self_hosted")


def test_recommended_tier_follows_priority(registry: Registry) -> None:
    for priority, tier in [("cost", "lean"), ("balanced", "balanced"), ("quality", "robust")]:
        rec = recommend(WizardInput(priority=priority), registry)
        assert next(c.id for c in rec.candidates if c.recommended) == tier


def test_model_ids_are_never_guessed(registry: Registry) -> None:
    stack, _, _ = build_stack(WizardInput(useCase="docs_qa", evaluation=True), "robust")
    models = [n for n in stack.nodes if n.componentRef.startswith(("model.", "embedding."))]
    assert models
    assert all(n.config.get("modelId") is None for n in models)
    _, report = validate_document(stack.model_dump(mode="json"), registry)
    # The design keeps modelId empty; validation only announces the documented default that will be used.
    announced = {q for d in report.diagnostics if d.ruleId == "node.config_default" for q in d.nodeIds}
    assert {"model", "embed", "judge"} <= announced


def test_deterministic_output() -> None:
    inp = WizardInput(useCase="support_agent", modelProvider="openai")
    a, _, _ = build_stack(inp, "balanced")
    b, _, _ = build_stack(inp, "balanced")
    assert semantic_hash(a) == semantic_hash(b)
    assert a.provenance is not None and a.provenance.origin == "wizard"


def test_shape_by_use_case() -> None:
    chat, _, _ = build_stack(WizardInput(useCase="chat"), "lean")
    support, _, _ = build_stack(WizardInput(useCase="support_agent"), "robust")
    refs = lambda s: {n.componentRef.split("@")[0] for n in s.nodes}  # noqa: E731
    assert "retrieval.dense" not in refs(chat)
    assert "evaluator.bundle" not in refs(chat)
    assert {"retrieval.dense", "toolkit.mcp-http", "ci.gate", "security.output"} <= refs(support)


def test_self_hosted_has_no_credential_and_confidential_adds_redaction() -> None:
    stack, notes, external = build_stack(WizardInput(modelProvider="self_hosted", dataSensitivity="confidential"), "robust")
    assert not external
    assert all(not n.credentialRefs for n in stack.nodes)
    assert any(p.rule == "redact_payloads" for p in stack.policies)
    assert any("Self-hosted" in u for u in notes["unknowns"])


def test_wizard_input_bounds() -> None:
    with pytest.raises(ValueError):
        WizardInput(name="")
    with pytest.raises(ValueError):
        WizardInput(expectedDailyUsers=-1)
    assert isinstance(StackSpec, type)
