from __future__ import annotations

import pytest
from pydantic import ValidationError

from iakare_core.ir.models import StackSpec
from iakare_core.registry.loader import REGISTERED_ADAPTERS, Registry, RegistryError
from iakare_core.registry.models import ComponentManifest


def test_every_example_ref_resolves(registry, stack_doc, legacy_doc):
    for doc in (stack_doc, legacy_doc):
        for node in doc["nodes"]:
            assert registry.get(node["componentRef"]) is not None, node["componentRef"]


VERIFIED_LIVE = {"model.gemini@0.1.0"}  # live run on 2026-12-07, see PROGRESS.md


def test_only_registered_adapters_are_executable(registry):
    comps = registry.components()
    assert len(comps) >= 20
    assert {c.ref for c in comps if c.executable} == set(REGISTERED_ADAPTERS)
    # Experimental until verified against the live provider (recorded in PROGRESS.md); only then implemented.
    assert {c.ref for c in comps if c.status.value == "implemented"} == VERIFIED_LIVE
    assert all(c.status.value == "experimental" for c in comps if c.executable and c.ref not in VERIFIED_LIVE)
    assert registry.summary()["implemented"] == len(VERIFIED_LIVE)


def test_model_providers_present(registry):
    ids = {c.id for c in registry.components()}
    assert {"model.gemini", "model.openai", "model.anthropic", "model.openai-compatible"} <= ids


def _minimal(**kw):
    base = {
        "id": "x.y",
        "version": "0.1.0",
        "category": "model",
        "displayName": "X",
        "description": "d",
        "deploymentModes": ["local"],
    }
    base.update(kw)
    return base


def test_executable_requires_registered_adapter():
    m = ComponentManifest.model_validate(_minimal(status="experimental", executable=True))
    with pytest.raises(RegistryError, match="adapter"):
        Registry([m])


def test_planned_cannot_be_executable():
    with pytest.raises(ValidationError):
        ComponentManifest.model_validate(_minimal(executable=True))


def test_duplicate_ports_rejected():
    port = {"id": "a", "direction": "output", "type": "x.v1"}
    with pytest.raises(ValidationError):
        ComponentManifest.model_validate(_minimal(ports=[port, port]))


def test_invalid_config_schema_rejected():
    m = ComponentManifest.model_validate(_minimal(configSchema={"type": "nope"}))
    with pytest.raises(RegistryError, match="invalid schema"):
        Registry([m])


def test_duplicate_manifest_rejected():
    m = ComponentManifest.model_validate(_minimal())
    with pytest.raises(RegistryError, match="duplicate"):
        Registry([m, m])


def test_template_instantiation(registry):
    inst = registry.instantiate_template("template.enterprise-rag@0.1.0", "rag", {"topK": 8})
    assert inst.templateRef == "template.enterprise-rag@0.1.0"
    assert inst.parameters["topK"] == 8
    assert {n.id for n in inst.nodes} >= {"retrieve", "index", "embed"}


def test_template_unknown_parameter(registry):
    with pytest.raises(RegistryError, match="unknown template parameters"):
        registry.instantiate_template("template.enterprise-rag@0.1.0", "rag", {"nope": 1})


def test_templates_validate_in_isolation(registry):
    from iakare_core.harness.validate import validate_stack

    for t in registry.templates():
        inst = registry.instantiate_template(t.ref, "sg")
        report = validate_stack(StackSpec.model_validate({"metadata": {"name": "t"}, "subgraphs": [inst.model_dump()]}), registry)
        blockers = [d for d in report.diagnostics if d.severity == "blocker"]
        # Only externally-provided inputs may be missing when a template stands alone.
        assert all(d.ruleId == "port.required_unconnected" for d in blockers), blockers


def test_extra_endpoint_ports_setting_is_parsed_strictly():
    from iakare_api.runtime.deps import extra_ports

    assert extra_ports("8091, 3000") == {8091, 3000}
    assert extra_ports("") == frozenset() and extra_ports("abc, 0, 70000, -1") == frozenset()
    assert extra_ports("8091, 8100-8102") == {8091, 8100, 8101, 8102} and extra_ports("8100 - 8100") == {8100}
    for bad in ("1-65535", "8102-8100", "0-5", "65530-65540", "8100-", "8100-8102-8104", "-"):
        assert extra_ports(bad) == frozenset(), bad
