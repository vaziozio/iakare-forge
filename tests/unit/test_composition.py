from __future__ import annotations

import copy

from evalmesh_core.composition.flatten import flatten
from evalmesh_core.harness.validate import validate_stack
from evalmesh_core.ir.canonical import semantic_hash
from evalmesh_core.ir.models import LayoutEntry, StackSpec


def _stack(registry, **kw):
    rag = registry.instantiate_template("template.enterprise-rag@0.1.0", "rag", {"topK": 7})
    agent = registry.instantiate_template("template.agent-toolkit@0.1.0", "agentkit", {"mcpBaseUrl": "http://mcp-demo:8000/mcp"})
    doc = {
        "metadata": {"name": "composed"},
        "nodes": [
            {"id": "entry", "componentRef": "runtime.http@0.1.0"},
            {"id": "response", "componentRef": "runtime.response@0.1.0"},
        ],
        "subgraphs": [rag.model_dump(mode="json"), agent.model_dump(mode="json")],
        "edges": [
            {"id": "c1", "source": {"node": "entry", "port": "request"}, "target": {"node": "agentkit", "port": "request"}},
            {
                "id": "c2",
                "source": {"node": "rag", "port": "retriever"},
                "target": {"node": "agentkit", "port": "retrieval"},
                "kind": "dependency",
            },
            {"id": "c3", "source": {"node": "agentkit", "port": "answer"}, "target": {"node": "response", "port": "answer"}},
        ],
        "entrypoints": [{"id": "chat", "node": "entry", "port": "request"}],
        "policies": [{"id": "consent", "rule": "require_explicit_consent_for_external_payloads"}],
    }
    doc.update(kw)
    return StackSpec.model_validate(doc)


def test_flatten_qualifies_ids_and_maps_public_ports(registry):
    g = flatten(_stack(registry))
    assert "rag/retrieve" in g.nodes and "agentkit/agent" in g.nodes
    pairs = {(e.source.node, e.source.port, e.target.node, e.target.port) for e in g.edges}
    assert ("entry", "request", "agentkit/agent", "request") in pairs
    assert ("rag/retrieve", "retriever", "agentkit/agent", "retrieval") in pairs
    assert ("agentkit/agent", "answer", "response", "answer") in pairs
    assert not g.diagnostics


def test_parameters_propagate(registry):
    g = flatten(_stack(registry))
    assert g.nodes["rag/retrieve"].node.config["topK"] == 7
    assert g.nodes["agentkit/mcp"].node.config["baseUrl"] == "http://mcp-demo:8000/mcp"


def test_composed_stack_validates_without_blockers(registry):
    report = validate_stack(_stack(registry), registry)
    assert report.counts["blocker"] == 0, [d.message for d in report.diagnostics if d.severity == "blocker"]
    assert report.nodeStates["rag"] == "pending"  # embed modelId unset inside the subgraph


def test_override_conflict_is_warning(registry):
    s = _stack(registry)
    s.subgraphs[0].nodes[[n.id for n in s.subgraphs[0].nodes].index("retrieve")].config["topK"] = 3
    report = validate_stack(s, registry)
    assert "subgraph.parameter_override_conflict" in {d.ruleId for d in report.diagnostics}
    assert flatten(s).nodes["rag/retrieve"].node.config["topK"] == 7  # binding wins


def test_collapse_and_layout_do_not_change_hash(registry):
    s = _stack(registry)
    base = semantic_hash(s)
    s2 = s.model_copy(deep=True)
    s2.layout = {"rag": LayoutEntry(x=10, y=10, collapsed=False)}
    s2.subgraphs[0].layout = {"retrieve": LayoutEntry(x=1, y=2)}
    assert semantic_hash(s2) == base


def test_template_and_manual_expansion_equivalent(registry):
    """Equivalence (spec 13): template instance vs the same graph authored by hand -> same flat graph modulo prefixes."""

    def normalize(stack: StackSpec) -> tuple:
        g = flatten(stack)
        strip = lambda q: q.split("/")[-1]  # noqa: E731
        nodes = sorted((strip(q), f.node.componentRef, repr(sorted(f.node.config.items()))) for q, f in g.nodes.items())
        edges = sorted((strip(e.source.node), e.source.port, strip(e.target.node), e.target.port, e.kind.value) for e in g.edges)
        return nodes, edges

    inst = registry.instantiate_template("template.enterprise-rag@0.1.0", "rag")
    via_template = StackSpec.model_validate({"metadata": {"name": "a"}, "subgraphs": [inst.model_dump(mode="json")]})
    manual_nodes = []
    for n in inst.nodes:
        n2 = n.model_copy(deep=True)
        for b in inst.parameterBindings:
            for t in b.targets:
                nid, key = t.split(".")
                if nid == n2.id and inst.parameters.get(b.parameter) is not None:
                    n2.config[key] = inst.parameters[b.parameter]
        manual_nodes.append(n2.model_dump(mode="json"))
    manual = StackSpec.model_validate(
        {"metadata": {"name": "a"}, "nodes": manual_nodes, "edges": [e.model_dump(mode="json") for e in inst.edges]}
    )
    assert normalize(via_template) == normalize(manual)


def test_unknown_public_port_and_missing_mapping(registry):
    s = _stack(registry)
    s.edges[1].source.port = "nope"
    s.subgraphs[1].publicPorts[0].targets[0].node = "ghost"
    report = validate_stack(s, registry)
    found = {d.ruleId for d in report.diagnostics}
    assert "edge.unknown_endpoint" in found
    assert "subgraph.public_port" in found


def test_output_public_port_must_map_once(registry):
    s = _stack(registry)
    pp = next(p for p in s.subgraphs[0].publicPorts if p.id == "retriever")
    pp.targets.append(copy.deepcopy(pp.targets[0]))
    assert "subgraph.public_port" in {d.ruleId for d in validate_stack(s, registry).diagnostics}


def test_binding_to_unknown_node(registry):
    s = _stack(registry)
    s.subgraphs[0].parameterBindings[0].targets = ["ghost.topK"]
    assert "subgraph.binding" in {d.ruleId for d in validate_stack(s, registry).diagnostics}


def test_duplicate_ids_across_nodes_and_subgraphs(registry):
    s = _stack(registry)
    s.nodes[0].id = "rag"
    assert "graph.duplicate_id" in {d.ruleId for d in validate_stack(s, registry).diagnostics}


def test_nested_subgraph_resolves(registry):
    inner = registry.instantiate_template("template.enterprise-rag@0.1.0", "inner")
    outer = {
        "id": "outer",
        "publicPorts": [{"id": "retriever", "direction": "output", "targets": [{"node": "inner", "port": "retriever"}]}],
        "subgraphs": [inner.model_dump(mode="json")],
    }
    s = _stack(registry)
    s.subgraphs[0] = s.subgraphs[0].model_validate(outer)
    s.edges[1].source.node = "outer"
    g = flatten(s)
    pairs = {(e.source.node, e.target.node) for e in g.edges}
    assert ("outer/inner/retrieve", "agentkit/agent") in pairs


def test_depth_limit(registry):
    sg: dict = {"id": "l0"}
    cur = sg
    for i in range(1, 10):
        child = {"id": f"l{i}"}
        cur["subgraphs"] = [child]
        cur = child
    s = StackSpec.model_validate({"metadata": {"name": "deep"}, "subgraphs": [sg]})
    assert "subgraph.depth" in {d.ruleId for d in validate_stack(s, registry).diagnostics}
