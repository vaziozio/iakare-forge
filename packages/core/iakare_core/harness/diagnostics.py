"""Diagnostic and report models (spec 05)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class Severity(StrEnum):
    blocker = "blocker"
    warning = "warning"
    info = "info"


class Rule(BaseModel):
    id: str
    version: int
    severity: Severity
    title: str
    remediation: str


RULES: dict[str, Rule] = {
    r.id: r
    for r in [
        Rule(
            id="schema.invalid",
            version=1,
            severity=Severity.blocker,
            title="Document does not match the IR schema",
            remediation="Fix the reported field.",
        ),
        Rule(
            id="graph.duplicate_id",
            version=1,
            severity=Severity.blocker,
            title="Duplicate identifier",
            remediation="Give every node, subgraph and edge a unique id within its scope.",
        ),
        Rule(
            id="graph.empty",
            version=1,
            severity=Severity.info,
            title="Architecture has no components",
            remediation="Add components from the catalog or a template.",
        ),
        Rule(
            id="graph.cycle",
            version=1,
            severity=Severity.blocker,
            title="Cycle in execution or dependency graph",
            remediation="Remove the cycle. Agent loops are bounded inside an agent node, not modelled as graph cycles.",
        ),
        Rule(
            id="registry.unknown_component",
            version=1,
            severity=Severity.blocker,
            title="Unknown component",
            remediation="Use a component from the registry; the planner may not invent components.",
        ),
        Rule(
            id="registry.unknown_version",
            version=1,
            severity=Severity.blocker,
            title="Component version not in registry",
            remediation="Pin a version available in the registry snapshot.",
        ),
        Rule(
            id="node.deployment_mode",
            version=1,
            severity=Severity.blocker,
            title="Unsupported deployment mode",
            remediation="Choose one of the deployment modes declared by the component.",
        ),
        Rule(
            id="node.config_schema",
            version=1,
            severity=Severity.blocker,
            title="Configuration does not match schema",
            remediation="Fix the configuration value.",
        ),
        Rule(
            id="node.config_incomplete",
            version=1,
            severity=Severity.warning,
            title="Configuration incomplete",
            remediation="Fill the required value before planning or running.",
        ),
        Rule(
            id="node.config_default",
            version=1,
            severity=Severity.info,
            title="Default value will be used",
            remediation="Runs use the documented default shown here. Pick a value to pin it in the design.",
        ),
        Rule(
            id="node.credential_unknown",
            version=1,
            severity=Severity.blocker,
            title="Unknown credential reference name",
            remediation="Use only credential names declared by the component.",
        ),
        Rule(
            id="node.credential_missing",
            version=1,
            severity=Severity.warning,
            title="Required credential reference missing",
            remediation="Add a secret:// reference; never paste the secret value.",
        ),
        Rule(
            id="node.disabled",
            version=1,
            severity=Severity.info,
            title="Component disabled",
            remediation="Disabled components are ignored by required-port checks.",
        ),
        Rule(
            id="node.not_executable",
            version=1,
            severity=Severity.info,
            title="Component has no runtime adapter yet",
            remediation="Design-time only: the component is planned and cannot execute until its adapter passes contract tests.",
        ),
        Rule(
            id="security.inline_secret",
            version=1,
            severity=Severity.blocker,
            title="Inline secret detected",
            remediation="Store the value in a secret backend and reference it with secret://.",
        ),
        Rule(
            id="security.memory_pii",
            version=1,
            severity=Severity.warning,
            title="Long-term memory may store personal identifiers that answers can repeat",
            remediation=(
                "Allow only the identifiers the use case needs (allowedPii), and add security.output with redactPii and "
                "piiAllow for public contacts, so stored identifiers are not repeated in answers unless intended."
            ),
        ),
        Rule(
            id="security.egress_consent",
            version=1,
            severity=Severity.warning,
            title="External data egress without consent policy",
            remediation="Add policy rule require_explicit_consent_for_external_payloads or use local components.",
        ),
        Rule(
            id="edge.unknown_endpoint",
            version=1,
            severity=Severity.blocker,
            title="Edge references unknown node or port",
            remediation="Connect existing nodes and ports.",
        ),
        Rule(
            id="edge.direction",
            version=1,
            severity=Severity.blocker,
            title="Edge direction invalid",
            remediation="Connect an output port to an input port.",
        ),
        Rule(
            id="edge.type_mismatch",
            version=1,
            severity=Severity.blocker,
            title="Incompatible port types",
            remediation="Connect ports with the same semantic type or insert an adapter component.",
        ),
        Rule(
            id="edge.kind_mismatch",
            version=1,
            severity=Severity.blocker,
            title="Edge kind does not match port contract",
            remediation="Use the edge kind declared by the ports (data, dependency, control, telemetry).",
        ),
        Rule(
            id="edge.cardinality",
            version=1,
            severity=Severity.blocker,
            title="Port cardinality exceeded",
            remediation="This input accepts a single connection.",
        ),
        Rule(
            id="edge.self_loop",
            version=1,
            severity=Severity.blocker,
            title="Edge connects a node to itself",
            remediation="Remove the edge.",
        ),
        Rule(
            id="edge.duplicate",
            version=1,
            severity=Severity.warning,
            title="Duplicate connection",
            remediation="Remove the redundant edge.",
        ),
        Rule(
            id="port.required_unconnected",
            version=1,
            severity=Severity.blocker,
            title="Required input not connected",
            remediation="Connect a compatible component to this input.",
        ),
        Rule(
            id="constraint.requires_any_input",
            version=1,
            severity=Severity.blocker,
            title="At least one input required",
            remediation="Connect at least one of the listed inputs.",
        ),
        Rule(
            id="subgraph.public_port",
            version=1,
            severity=Severity.blocker,
            title="Invalid public port mapping",
            remediation="Map each public port to existing internal ports; outputs map to exactly one port.",
        ),
        Rule(
            id="subgraph.binding",
            version=1,
            severity=Severity.blocker,
            title="Invalid parameter binding",
            remediation="Bind parameters to existing internal nodes as <node>.<configKey>.",
        ),
        Rule(
            id="subgraph.parameter_override_conflict",
            version=1,
            severity=Severity.warning,
            title="Parameter overrides an explicit internal value",
            remediation="The bound parameter wins; remove the internal value or change the parameter.",
        ),
        Rule(
            id="subgraph.depth",
            version=1,
            severity=Severity.blocker,
            title="Subgraph nesting too deep",
            remediation="Flatten nesting to at most 8 levels.",
        ),
        Rule(
            id="subgraph.unknown_template",
            version=1,
            severity=Severity.info,
            title="Template not in registry",
            remediation="The instance is self-contained; upgrades require the template.",
        ),
        Rule(
            id="entrypoint.unknown",
            version=1,
            severity=Severity.blocker,
            title="Entrypoint references unknown node or port",
            remediation="Point the entrypoint to an existing node port.",
        ),
        Rule(
            id="policy.unknown_rule",
            version=1,
            severity=Severity.warning,
            title="Unknown policy rule",
            remediation="Use a rule known by the policy engine; unknown rules are not enforced.",
        ),
    ]
}


class Diagnostic(BaseModel):
    id: str
    ruleId: str
    ruleVersion: int
    severity: Severity
    status: Literal["fail", "unknown"] = "fail"
    message: str
    remediation: str
    nodeIds: list[str] = Field(default_factory=list)
    edgeIds: list[str] = Field(default_factory=list)
    path: str | None = None
    evidenceType: Literal["static"] = "static"
    estimatedVsMeasured: Literal["n/a"] = "n/a"


def make_diagnostic(
    rule_id: str,
    message: str,
    *,
    node_ids: list[str] | None = None,
    edge_ids: list[str] | None = None,
    path: str | None = None,
    status: Literal["fail", "unknown"] = "fail",
    severity: Severity | None = None,
) -> Diagnostic:
    rule = RULES[rule_id]
    nodes = sorted(set(node_ids or []))
    edges = sorted(set(edge_ids or []))
    key = "|".join([rule_id, ",".join(nodes), ",".join(edges), path or "", message])
    return Diagnostic(
        id=hashlib.sha256(key.encode()).hexdigest()[:16],
        ruleId=rule_id,
        ruleVersion=rule.version,
        severity=severity or rule.severity,
        status=status,
        message=message,
        remediation=rule.remediation,
        nodeIds=nodes,
        edgeIds=edges,
        path=path,
    )


NodeState = Literal["configured", "pending", "invalid", "disabled"]


class ValidationReport(BaseModel):
    status: Literal["passed", "passed_with_warnings", "blocked"]
    semanticHash: str | None
    registryVersion: str
    observedAt: datetime
    counts: dict[str, int]
    diagnostics: list[Diagnostic]
    nodeStates: dict[str, NodeState]
    executable: bool = False
    notes: list[str] = Field(default_factory=list)

    @staticmethod
    def build(
        diagnostics: list[Diagnostic],
        node_states: dict[str, NodeState],
        semantic_hash: str | None,
        registry_version: str,
        notes: list[str] | None = None,
    ) -> ValidationReport:
        uniq: dict[str, Diagnostic] = {}
        for d in diagnostics:
            uniq.setdefault(d.id, d)
        order = {Severity.blocker: 0, Severity.warning: 1, Severity.info: 2}
        diags = sorted(uniq.values(), key=lambda d: (order[d.severity], d.ruleId, d.nodeIds, d.edgeIds, d.message))
        counts = {s.value: sum(1 for d in diags if d.severity == s) for s in Severity}
        if counts["blocker"]:
            status: Literal["passed", "passed_with_warnings", "blocked"] = "blocked"
        elif counts["warning"]:
            status = "passed_with_warnings"
        else:
            status = "passed"
        return ValidationReport(
            status=status,
            semanticHash=semantic_hash,
            registryVersion=registry_version,
            observedAt=datetime.now(UTC),
            counts=counts,
            diagnostics=diags,
            nodeStates=node_states,
            executable=False,
            notes=notes or [],
        )
