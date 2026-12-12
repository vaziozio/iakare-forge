"""Structural validation of a StackSpec against the registry. Deterministic, no network, no LLM."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from iakare_core.composition.flatten import FlatEdge, FlatGraph, FlatNode, flatten
from iakare_core.harness.diagnostics import Diagnostic, NodeState, Severity, ValidationReport, make_diagnostic
from iakare_core.ir.canonical import semantic_hash
from iakare_core.ir.models import EdgeKind, StackSpec, parse_component_ref
from iakare_core.registry.loader import Registry
from iakare_core.registry.models import ComponentManifest, ComponentStatus, PortSpec
from iakare_core.security.secrets import find_inline_secrets

KNOWN_POLICY_RULES = frozenset(
    {
        "enforce_document_acl",
        "deny_unapproved_writes",
        "require_explicit_consent_for_external_payloads",
        "redact_payloads",
        "fail_closed_on_missing_evidence",
    }
)
EGRESS_CONSENT_RULE = "require_explicit_consent_for_external_payloads"


def schema_error_diagnostics(exc: ValidationError) -> list[Diagnostic]:
    out = []
    for err in exc.errors()[:50]:
        loc = ".".join(str(p) for p in err["loc"])
        out.append(make_diagnostic("schema.invalid", f"{loc}: {err['msg']}", path=loc))
    return out


def _check_nodes(graph: FlatGraph, registry: Registry, diags: list[Diagnostic]) -> dict[str, ComponentManifest]:
    resolved: dict[str, ComponentManifest] = {}
    not_executable: dict[str, list[str]] = defaultdict(list)
    for qid, flat in sorted(graph.nodes.items()):
        node = flat.node
        name, _version = parse_component_ref(node.componentRef)
        manifest = registry.get(node.componentRef)
        if manifest is None:
            rule = "registry.unknown_version" if registry.has_name(name) else "registry.unknown_component"
            diags.append(make_diagnostic(rule, f"'{qid}': component {node.componentRef} not found in registry", node_ids=[qid]))
            continue
        resolved[qid] = manifest
        if not manifest.executable:
            not_executable[manifest.ref].append(qid)
        if not node.enabled:
            diags.append(make_diagnostic("node.disabled", f"'{qid}' is disabled", node_ids=[qid]))
        if node.deploymentMode not in manifest.deploymentModes:
            allowed = ", ".join(m.value for m in manifest.deploymentModes)
            diags.append(
                make_diagnostic(
                    "node.deployment_mode",
                    f"'{qid}': mode '{node.deploymentMode.value}' not supported (allowed: {allowed})",
                    node_ids=[qid],
                )
            )
        secret_paths = list(find_inline_secrets(node.config))
        for p in secret_paths:
            diags.append(
                make_diagnostic(
                    "security.inline_secret", f"'{qid}': config.{p} looks like an inline secret", node_ids=[qid], path=f"config.{p}"
                )
            )
        if not secret_paths:
            validator = Draft202012Validator(manifest.configSchema)
            for err in sorted(validator.iter_errors(node.config), key=lambda e: list(e.absolute_path)):
                loc = ".".join(str(p) for p in err.absolute_path) or "(root)"
                # Never echo submitted values: report location and validator only.
                diags.append(
                    make_diagnostic(
                        "node.config_schema",
                        f"'{qid}': config.{loc} fails '{err.validator}' check",
                        node_ids=[qid],
                        path=f"config.{loc}",
                    )
                )
        for key in manifest.constraints.readinessRequired:
            if (fb := manifest.constraints.fallback_for(key, node.config)) is not None:
                diags.append(
                    make_diagnostic(
                        "node.config_default",
                        f"'{qid}': '{key}' is not set: the default '{fb.value}' will be used",
                        node_ids=[qid],
                        path=f"config.{key}",
                    )
                )
            elif node.config.get(key) is None:
                diags.append(
                    make_diagnostic("node.config_incomplete", f"'{qid}': '{key}' is not set", node_ids=[qid], path=f"config.{key}")
                )
        declared = manifest.credential_names()
        for cred in node.credentialRefs:
            if cred not in declared:
                diags.append(
                    make_diagnostic("node.credential_unknown", f"'{qid}': credential '{cred}' not declared by component", node_ids=[qid])
                )
        for cred in manifest.credentialSchema.get("required", []):
            if cred not in node.credentialRefs:
                diags.append(make_diagnostic("node.credential_missing", f"'{qid}': credential reference '{cred}' missing", node_ids=[qid]))
    for ref, qids in sorted(not_executable.items()):
        manifest = registry.get(ref)
        status = manifest.status.value if manifest else ComponentStatus.planned.value
        milestone = f", target {manifest.targetMilestone}" if manifest and manifest.targetMilestone else ""
        diags.append(make_diagnostic("node.not_executable", f"{ref} is {status} (no runtime adapter{milestone})", node_ids=qids))
    return resolved


def _port(resolved: dict[str, ComponentManifest], qid: str, port: str) -> PortSpec | None:
    m = resolved.get(qid)
    return m.port(port) if m else None


def _check_edges(graph: FlatGraph, resolved: dict[str, ComponentManifest], diags: list[Diagnostic]) -> list[FlatEdge]:
    valid: list[FlatEdge] = []
    seen_pairs: dict[tuple[str, str, str, str], str] = {}
    for e in graph.edges:
        ids = [e.origin_edge]
        nodes = [e.source.node, e.target.node]
        if e.source.node not in graph.nodes or e.target.node not in graph.nodes:
            missing = e.source.node if e.source.node not in graph.nodes else e.target.node
            diags.append(
                make_diagnostic("edge.unknown_endpoint", f"Edge '{e.origin_edge}' references unknown node '{missing}'", edge_ids=ids)
            )
            continue
        if e.source.node == e.target.node:
            diags.append(
                make_diagnostic(
                    "edge.self_loop", f"Edge '{e.origin_edge}' connects '{e.source.node}' to itself", edge_ids=ids, node_ids=nodes
                )
            )
            continue
        if e.source.node not in resolved or e.target.node not in resolved:
            continue  # unknown component already reported
        sp = _port(resolved, e.source.node, e.source.port)
        tp = _port(resolved, e.target.node, e.target.port)
        if sp is None or tp is None:
            which = f"{e.source.node}.{e.source.port}" if sp is None else f"{e.target.node}.{e.target.port}"
            diags.append(
                make_diagnostic(
                    "edge.unknown_endpoint", f"Edge '{e.origin_edge}': port '{which}' does not exist", edge_ids=ids, node_ids=nodes
                )
            )
            continue
        if sp.direction != "output" or tp.direction != "input":
            diags.append(
                make_diagnostic(
                    "edge.direction",
                    f"Edge '{e.origin_edge}' must connect an output to an input "
                    f"({e.source.node}.{sp.id} is {sp.direction}, {e.target.node}.{tp.id} is {tp.direction})",
                    edge_ids=ids,
                    node_ids=nodes,
                )
            )
            continue
        if sp.type != tp.type:
            diags.append(
                make_diagnostic(
                    "edge.type_mismatch",
                    f"Edge '{e.origin_edge}': {sp.type} cannot connect to {tp.type}",
                    edge_ids=ids,
                    node_ids=nodes,
                )
            )
            continue
        if not (sp.kind == tp.kind == e.kind):
            diags.append(
                make_diagnostic(
                    "edge.kind_mismatch",
                    f"Edge '{e.origin_edge}' is '{e.kind.value}' but ports declare '{tp.kind.value}'",
                    edge_ids=ids,
                    node_ids=nodes,
                )
            )
            continue
        pair = (e.source.node, e.source.port, e.target.node, e.target.port)
        if pair in seen_pairs:
            diags.append(
                make_diagnostic(
                    "edge.duplicate",
                    f"Edge '{e.origin_edge}' duplicates '{seen_pairs[pair]}'",
                    edge_ids=[e.origin_edge, seen_pairs[pair]],
                    node_ids=nodes,
                )
            )
            continue
        seen_pairs[pair] = e.origin_edge
        valid.append(e)
    return valid


def _check_ports(graph: FlatGraph, resolved: dict[str, ComponentManifest], edges: list[FlatEdge], diags: list[Diagnostic]) -> None:
    incoming: dict[tuple[str, str], list[FlatEdge]] = defaultdict(list)
    for e in edges:
        incoming[(e.target.node, e.target.port)].append(e)
    for qid, manifest in sorted(resolved.items()):
        if not graph.nodes[qid].node.enabled:
            continue
        for p in manifest.ports:
            if p.direction != "input":
                continue
            conns = incoming.get((qid, p.id), [])
            if p.cardinality == "one" and len(conns) > 1:
                diags.append(
                    make_diagnostic(
                        "edge.cardinality",
                        f"'{qid}.{p.id}' accepts one connection, has {len(conns)}",
                        node_ids=[qid],
                        edge_ids=[c.origin_edge for c in conns],
                    )
                )
            if p.required and not conns:
                diags.append(make_diagnostic("port.required_unconnected", f"'{qid}.{p.id}' ({p.type}) is required", node_ids=[qid]))
        any_of = manifest.constraints.requiresAnyInput
        if any_of and not any(incoming.get((qid, name)) for name in any_of):
            diags.append(make_diagnostic("constraint.requires_any_input", f"'{qid}' needs one of: {', '.join(any_of)}", node_ids=[qid]))


def _find_cycle(nodes: list[str], edges: list[tuple[str, str]]) -> list[str] | None:
    adj: dict[str, list[str]] = defaultdict(list)
    for s, t in edges:
        adj[s].append(t)
    for targets in adj.values():
        targets.sort()
    color: dict[str, int] = {}
    stack: list[str] = []

    def dfs(u: str) -> list[str] | None:
        color[u] = 1
        stack.append(u)
        for v in adj.get(u, []):
            if color.get(v) == 1:
                return [*stack[stack.index(v) :], v]
            if color.get(v) is None:
                found = dfs(v)
                if found:
                    return found
        stack.pop()
        color[u] = 2
        return None

    for n in sorted(nodes):
        if color.get(n) is None:
            found = dfs(n)
            if found:
                return found
    return None


def _check_cycles(graph: FlatGraph, edges: list[FlatEdge], diags: list[Diagnostic]) -> None:
    groups = {
        "execution (data/control)": {EdgeKind.data, EdgeKind.control},
        "dependency": {EdgeKind.dependency},
    }
    for label, kinds in groups.items():
        pairs = [(e.source.node, e.target.node) for e in edges if e.kind in kinds]
        cycle = _find_cycle(list(graph.nodes), pairs)
        if cycle:
            cyc_edges = [e.origin_edge for e in edges if e.kind in kinds and e.source.node in cycle and e.target.node in cycle]
            diags.append(
                make_diagnostic("graph.cycle", f"Cycle in {label} graph: {' -> '.join(cycle)}", node_ids=cycle, edge_ids=cyc_edges)
            )


def _check_public_ports(graph: FlatGraph, resolved: dict[str, ComponentManifest], diags: list[Diagnostic]) -> None:
    for fp in graph.public_ports:
        specs: list[PortSpec] = []
        for ep in fp.endpoints:
            spec = _port(resolved, ep.node, ep.port)
            if ep.node in resolved and spec is None:
                diags.append(
                    make_diagnostic(
                        "subgraph.public_port",
                        f"Public port '{fp.port.id}' of '{fp.subgraph}' maps to missing port '{ep.node}.{ep.port}'",
                        node_ids=[fp.subgraph],
                    )
                )
            elif spec is not None:
                if spec.direction != fp.port.direction:
                    diags.append(
                        make_diagnostic(
                            "subgraph.public_port",
                            f"Public port '{fp.port.id}' of '{fp.subgraph}' is {fp.port.direction} "
                            f"but '{ep.node}.{ep.port}' is {spec.direction}",
                            node_ids=[fp.subgraph],
                        )
                    )
                specs.append(spec)
        if len({(s.type, s.kind) for s in specs}) > 1:
            diags.append(
                make_diagnostic(
                    "subgraph.public_port",
                    f"Public port '{fp.port.id}' of '{fp.subgraph}' fans out to incompatible port types",
                    node_ids=[fp.subgraph],
                )
            )


def _check_document(
    stack: StackSpec, graph: FlatGraph, registry: Registry, resolved: dict[str, ComponentManifest], diags: list[Diagnostic]
) -> None:
    def scan(obj: Any, where: str) -> None:
        for p in find_inline_secrets(obj):
            diags.append(make_diagnostic("security.inline_secret", f"{where}.{p} looks like an inline secret", path=f"{where}.{p}"))

    scan(stack.requirements, "requirements")
    scan(stack.runtime, "runtime")
    for pol in stack.policies:
        scan(pol.params, f"policies.{pol.id}.params")
    for qid, sg in graph.subgraphs.items():
        scan(sg.parameters, f"subgraphs.{qid}.parameters")
        if sg.templateRef and registry.get_template(sg.templateRef) is None:
            diags.append(
                make_diagnostic("subgraph.unknown_template", f"'{qid}': template {sg.templateRef} not in registry", node_ids=[qid])
            )

    top_nodes = {n.id for n in stack.nodes}
    top_sgs = {s.id: s for s in stack.subgraphs}
    for ep in stack.entrypoints:
        ok = False
        if ep.node in top_nodes:
            ok = _port(resolved, ep.node, ep.port) is not None or ep.node not in resolved
        elif ep.node in top_sgs:
            ok = any(pp.id == ep.port for pp in top_sgs[ep.node].publicPorts)
        if not ok:
            diags.append(
                make_diagnostic("entrypoint.unknown", f"Entrypoint '{ep.id}' references unknown '{ep.node}.{ep.port}'", node_ids=[ep.node])
            )

    for pol in stack.policies:
        if pol.rule not in KNOWN_POLICY_RULES:
            diags.append(
                make_diagnostic("policy.unknown_rule", f"Policy '{pol.id}': rule '{pol.rule}' is not known and will not be enforced")
            )

    egress_nodes = [qid for qid, m in resolved.items() if m.dataHandling.egress == "external" and graph.nodes[qid].node.enabled]
    if egress_nodes and not any(p.rule == EGRESS_CONSENT_RULE for p in stack.policies):
        diags.append(
            make_diagnostic(
                "security.egress_consent",
                "Components send data to external providers and no egress consent policy is declared",
                node_ids=egress_nodes,
                status="unknown",
            )
        )
    enabled = [f.node for f in graph.nodes.values() if f.node.enabled]
    output_redacts = any(n.componentRef.startswith("security.output@") and n.config.get("redactPii") for n in enabled)
    for qid, flat in graph.nodes.items():
        node = flat.node
        allowed = node.config.get("allowedPii") if node.componentRef.startswith("memory.longterm@") else None
        if node.enabled and allowed and not output_redacts:
            diags.append(
                make_diagnostic(
                    "security.memory_pii",
                    f"'{qid}' may store {', '.join(sorted(map(str, allowed)))} in facts and no output guardrail redacts personal data",
                    node_ids=[qid],
                )
            )
    if not graph.nodes:
        diags.append(make_diagnostic("graph.empty", "The architecture has no components"))


def _node_states(graph: FlatGraph, diags: list[Diagnostic]) -> dict[str, NodeState]:
    states: dict[str, NodeState] = {}
    by_node: dict[str, list[Diagnostic]] = defaultdict(list)
    for d in diags:
        for n in d.nodeIds:
            by_node[n].append(d)
    ids = list(graph.nodes) + list(graph.subgraphs)
    for qid in sorted(ids):
        flat: FlatNode | None = graph.nodes.get(qid)
        if flat is not None and not flat.node.enabled:
            states[qid] = "disabled"
            continue
        # A subgraph aggregates the state of everything inside it.
        related = list(by_node.get(qid, []))
        if qid in graph.subgraphs:
            prefix = qid + "/"
            for other, ds in by_node.items():
                if other.startswith(prefix):
                    related.extend(ds)
        if any(d.severity == Severity.blocker for d in related):
            states[qid] = "invalid"
        elif any(d.ruleId in {"node.config_incomplete", "node.credential_missing"} for d in related):
            states[qid] = "pending"
        else:
            states[qid] = "configured"
    return states


def validate_stack(stack: StackSpec, registry: Registry, notes: list[str] | None = None) -> ValidationReport:
    diags: list[Diagnostic] = []
    graph = flatten(stack)
    diags.extend(graph.diagnostics)
    resolved = _check_nodes(graph, registry, diags)
    edges = _check_edges(graph, resolved, diags)
    _check_ports(graph, resolved, edges, diags)
    _check_cycles(graph, edges, diags)
    _check_public_ports(graph, resolved, diags)
    _check_document(stack, graph, registry, resolved, diags)
    return ValidationReport.build(diags, _node_states(graph, diags), semantic_hash(stack), registry.version, notes)


def validate_document(doc: dict[str, Any], registry: Registry) -> tuple[StackSpec | None, ValidationReport]:
    """Validate an untrusted mapping (any supported apiVersion)."""
    from iakare_core.ir.migrate import MigrationError, parse_stack

    def port_kind(ref: str, port: str) -> str | None:
        m = registry.get(ref)
        p = m.port(port) if m else None
        return p.kind.value if p else None

    try:
        stack, notes = parse_stack(doc, port_kind)
    except MigrationError as exc:
        d = make_diagnostic("schema.invalid", str(exc), path="apiVersion")
        return None, ValidationReport.build([d], {}, None, registry.version)
    except ValidationError as exc:
        return None, ValidationReport.build(schema_error_diagnostics(exc), {}, None, registry.version)
    return stack, validate_stack(stack, registry, notes)
