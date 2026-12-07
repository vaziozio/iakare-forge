from __future__ import annotations

import copy

import pytest

from iakare_core.harness.validate import validate_document, validate_stack
from iakare_core.ir.models import StackSpec


def rules(report, severity=None):
    return {d.ruleId for d in report.diagnostics if severity is None or d.severity == severity}


def run(doc, registry):
    stack, report = validate_document(doc, registry)
    assert stack is not None, report.diagnostics
    return report


def node(doc, node_id):
    return next(n for n in doc["nodes"] if n["id"] == node_id)


def edge(doc, edge_id):
    return next(e for e in doc["edges"] if e["id"] == edge_id)


def test_example_has_no_blockers(stack_doc, registry):
    report = run(stack_doc, registry)
    assert report.status == "passed_with_warnings"
    assert report.counts["blocker"] == 0
    assert report.executable is False
    # An empty Gemini modelId runs with the documented default: reported as info, never written into the design.
    assert report.nodeStates["model"] == "configured"
    defaults = [d for d in report.diagnostics if d.ruleId == "node.config_default" and d.nodeIds == ["model"]]
    assert len(defaults) == 1 and defaults[0].severity == "info" and "will be used" in defaults[0].message
    assert node(stack_doc, "model")["config"].get("modelId") is None
    assert report.nodeStates["chunk"] == "configured"


def test_egress_unknown_never_passes(stack_doc, registry):
    report = run(stack_doc, registry)
    egress = [d for d in report.diagnostics if d.ruleId == "security.egress_consent"]
    assert egress and egress[0].status == "unknown"
    assert report.status != "passed"


def test_planned_components_reported_not_executable(stack_doc, registry):
    report = run(stack_doc, registry)
    assert "node.not_executable" in rules(report, "info")


@pytest.mark.parametrize(
    ("mutate", "rule"),
    [
        (lambda d: node(d, "model").__setitem__("componentRef", "model.nope@0.1.0"), "registry.unknown_component"),
        (lambda d: node(d, "model").__setitem__("componentRef", "model.gemini@9.9.9"), "registry.unknown_version"),
        (lambda d: node(d, "chunk").__setitem__("deploymentMode", "managed"), "node.deployment_mode"),
        (lambda d: node(d, "chunk")["config"].__setitem__("chunkSize", 1), "node.config_schema"),
        (lambda d: node(d, "chunk")["config"].__setitem__("unknownKey", 1), "node.config_schema"),
        (lambda d: node(d, "model")["config"].__setitem__("apiKey", "AIzaSyD-not-a-real-key-000000000000000"), "security.inline_secret"),
        (lambda d: node(d, "model")["config"].__setitem__("note", "sk-abcdefghijklmnopqrstuvwxyz0123"), "security.inline_secret"),
        (lambda d: node(d, "model")["credentialRefs"].__setitem__("other", "secret://x"), "node.credential_unknown"),
        (lambda d: edge(d, "e2")["target"].__setitem__("port", "nope"), "edge.unknown_endpoint"),
        (lambda d: edge(d, "e2")["target"].__setitem__("node", "ghost"), "edge.unknown_endpoint"),
        (lambda d: edge(d, "e17")["target"].__setitem__("port", "toolkit"), "edge.type_mismatch"),
        (lambda d: edge(d, "e17").__setitem__("kind", "data"), "edge.kind_mismatch"),
        (
            lambda d: edge(d, "e2").update(source={"node": "chunk", "port": "parsed"}, target={"node": "parser", "port": "parsed"}),
            "edge.direction",
        ),
        (
            lambda d: d["edges"].append(
                {
                    "id": "x1",
                    "source": {"node": "judge", "port": "inference"},
                    "target": {"node": "agent", "port": "model"},
                    "kind": "dependency",
                }
            ),
            "edge.cardinality",
        ),
        (lambda d: d["edges"].remove(edge(d, "e17")), "port.required_unconnected"),
        (lambda d: [d["edges"].remove(edge(d, i)) for i in ("e9", "e10")], "constraint.requires_any_input"),
        (lambda d: d["nodes"].append(copy.deepcopy(node(d, "chunk"))), "graph.duplicate_id"),
        (
            lambda d: d["edges"].append(
                {"id": "loop", "source": {"node": "out", "port": "allowed"}, "target": {"node": "out", "port": "input"}, "kind": "data"}
            ),
            "edge.self_loop",
        ),
        (lambda d: d["entrypoints"].append({"id": "bad", "node": "entry", "port": "nope"}), "entrypoint.unknown"),
        (lambda d: d["edges"].append(copy.deepcopy(edge(d, "e8")) | {"id": "dup"}), "edge.duplicate"),
    ],
)
def test_rule_fires(stack_doc, registry, mutate, rule):
    mutate(stack_doc)
    assert rule in rules(run(stack_doc, registry))


def test_unknown_policy_rule_warns(stack_doc, registry):
    stack_doc["policies"].append({"id": "p", "rule": "do_magic"})
    assert "policy.unknown_rule" in rules(run(stack_doc, registry), "warning")


def test_missing_required_credential_is_pending(stack_doc, registry):
    node(stack_doc, "model")["credentialRefs"] = {}
    report = run(stack_doc, registry)
    assert "node.credential_missing" in rules(report)
    assert report.nodeStates["model"] == "pending"


def test_cycle_detected(registry):
    doc = {
        "apiVersion": "iakare-forge/v2alpha1",
        "kind": "StackSpec",
        "metadata": {"name": "cycle"},
        "nodes": [
            {"id": "g1", "componentRef": "security.input@0.1.0"},
            {"id": "g2", "componentRef": "security.input@0.1.0"},
        ],
        "edges": [
            {"id": "a", "source": {"node": "g1", "port": "allowed"}, "target": {"node": "g2", "port": "input"}},
            {"id": "b", "source": {"node": "g2", "port": "allowed"}, "target": {"node": "g1", "port": "input"}},
        ],
    }
    report = run(doc, registry)
    cyc = [d for d in report.diagnostics if d.ruleId == "graph.cycle"]
    assert cyc and set(cyc[0].nodeIds) == {"g1", "g2"}
    assert report.nodeStates["g1"] == "invalid"


def test_invalid_schema_returns_report_without_stack(registry):
    stack, report = validate_document({"apiVersion": "iakare-forge/v2alpha1", "kind": "StackSpec"}, registry)
    assert stack is None
    assert report.status == "blocked"
    assert "schema.invalid" in rules(report)


def test_schema_errors_do_not_echo_values(registry):
    secret = "sk-should-never-appear-0123456789abcdef"
    doc = {
        "apiVersion": "iakare-forge/v2alpha1",
        "kind": "StackSpec",
        "metadata": {"name": "x"},
        "nodes": [{"id": "m", "componentRef": "model.gemini@0.1.0", "credentialRefs": {"api": secret}}],
    }
    _, report = validate_document(doc, registry)
    assert secret not in report.model_dump_json()


def test_config_errors_do_not_echo_values(stack_doc, registry):
    node(stack_doc, "chunk")["config"]["chunkSize"] = "sensitive-value-xyz"
    report = run(stack_doc, registry)
    assert "sensitive-value-xyz" not in report.model_dump_json()


def test_disabled_node_skips_required_ports(stack_doc, registry):
    stack_doc["edges"].remove(edge(stack_doc, "e17"))
    node(stack_doc, "agent")["enabled"] = False
    report = run(stack_doc, registry)
    assert "port.required_unconnected" not in rules(report)
    assert report.nodeStates["agent"] == "disabled"


def test_empty_stack(registry):
    report = validate_stack(StackSpec.model_validate({"metadata": {"name": "e"}}), registry)
    assert report.status == "passed"
    assert "graph.empty" in rules(report)


def test_report_is_deterministic(stack_doc, registry):
    a = run(copy.deepcopy(stack_doc), registry)
    b = run(copy.deepcopy(stack_doc), registry)
    assert [d.id for d in a.diagnostics] == [d.id for d in b.diagnostics]
