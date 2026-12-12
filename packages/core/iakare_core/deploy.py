"""Deployment plan (ADR-0028): a pure, deterministic function from a saved version and the observed context to typed,
ordered operations with an impact summary and a hash. The API gathers the inputs and runs the probes; nothing here
does I/O. A plan never deletes anything, and its only change is which saved version is the environment's release.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Literal

from iakare_core.ir.canonical import canonical_json

PLAN_VERSION = "deploy-v1"
APPROVAL_TTL_S = 3600
ENVIRONMENTS = ("local",)

DependencyKind = Literal["model", "embedding", "vector_index", "toolkit", "reranker"]


@dataclass(frozen=True)
class Dependency:
    """An external system the version uses. Configuration summary only: references, never secret values."""

    kind: DependencyKind
    node: str
    component: str
    detail: dict[str, Any]
    credential_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlanInput:
    stack_id: str
    environment: str
    revision: int
    revision_hash: str
    registry_snapshot: str
    current_release: int | None
    credentials_set: frozenset[str]
    dependencies: tuple[Dependency, ...]
    data_sent_to: tuple[str, ...] = ()  # providers that receive questions or passages (egress)
    write_tools: tuple[str, ...] = ()  # toolkit.tool allowed with the user's confirmation
    limits: dict[str, Any] = field(default_factory=dict)  # deadlineMs, maxCostUsd, maxDailyEvaluationCostUsd…
    trace_export: bool = False


def _probes(dep: Dependency) -> list[str]:
    if dep.kind in ("model", "embedding"):
        return ["provider lists its models (free call)", f"model {dep.detail.get('modelId') or '(default)'} is listed"]
    if dep.kind == "vector_index":
        return ["vector store answers its health check"]
    if dep.kind == "reranker":
        return ["reranker answers /info (free call)", f"it serves {dep.detail.get('modelId')} as a re-ranker"]
    return ["MCP server lists its tools", "every allowed tool is offered with its pinned schema"]


def build(inp: PlanInput) -> dict[str, Any]:
    """The plan body (without id or timestamps) and its hash. Blockers list unmet preconditions: such a plan can be
    read but not approved."""
    if inp.environment not in ENVIRONMENTS:
        raise ValueError(f"unknown environment {inp.environment!r}; supported: {', '.join(ENVIRONMENTS)}")
    operations: list[dict[str, Any]] = []
    blockers: list[str] = []
    for dep in sorted(inp.dependencies, key=lambda d: (d.kind, d.node)):
        pre = [{"check": "credential_set", "ref": ref, "met": ref in inp.credentials_set} for ref in sorted(dep.credential_refs)]
        blockers += [f"{dep.node}: credential {p['ref']} is not set" for p in pre if not p["met"]]
        operations.append(
            {
                "type": "connect_existing",
                "target": dep.kind,
                "node": dep.node,
                "component": dep.component,
                "detail": dep.detail,
                "preconditions": pre,
                "probes": _probes(dep),
                "changes": "nothing: a check that the existing system is reachable as configured",
            }
        )
    operations.append(
        {
            "type": "configure_local",
            "target": "release",
            "environment": inp.environment,
            "before": inp.current_release,
            "after": inp.revision,
            "changes": (
                f"requests that name no version are served by v{inp.revision}"
                + (f" instead of v{inp.current_release}" if inp.current_release else " (until now: the latest saved version)")
            ),
        }
    )
    operations.append(
        {
            "type": "verify",
            "target": "release",
            "probes": sorted({p for op in operations if op["type"] == "connect_existing" for p in op["probes"]}),
            "smoke": "only when requested: it sends one real request (cost)",
        }
    )
    for i, op in enumerate(operations, start=1):
        op["step"] = i
    if inp.current_release == inp.revision:
        blockers.append(f"v{inp.revision} is already the release of {inp.environment}")
    body = {
        "planVersion": PLAN_VERSION,
        "stackId": inp.stack_id,
        "environment": inp.environment,
        "revision": inp.revision,
        "revisionHash": inp.revision_hash,
        "registrySnapshot": inp.registry_snapshot,
        "currentRelease": inp.current_release,
        "operations": operations,
        "impact": {
            "requests": operations[-2]["changes"],
            "dataSentTo": sorted(inp.data_sent_to),
            "writeToolsWithConfirmation": sorted(inp.write_tools),
            "limits": dict(sorted(inp.limits.items())),
            "traceExport": inp.trace_export,
            "cost": "not estimated before traffic; runs and evaluations carry estimates once they happen (ADR-0022)",
            "deletes": "nothing",
        },
        "blockers": blockers,
    }
    return body | {"hash": plan_hash(body)}


def plan_hash(body: dict[str, Any]) -> str:
    content = {k: v for k, v in body.items() if k != "hash"}
    return "sha256:" + hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()


def changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Why a recomputed plan no longer matches an approved one (empty when the hashes match)."""
    if old.get("hash") == new.get("hash"):
        return []
    reasons = []
    labels = {
        "revision": "the version",
        "revisionHash": "the content of the version",
        "registrySnapshot": "the component registry",
        "currentRelease": "the current release",
    }
    for key, label in labels.items():
        if old.get(key) != new.get(key):
            reasons.append(f"{label} changed ({old.get(key)} → {new.get(key)})")
    if old.get("operations") != new.get("operations") and not reasons:
        reasons.append("an external dependency or a credential changed")
    if old.get("impact") != new.get("impact") and not reasons:
        reasons.append("the impact changed")
    return reasons or ["the plan changed"]


def registry_snapshot(manifests: dict[str, Any]) -> str:
    """Hash of the manifests a version uses (component ref -> manifest JSON)."""
    return "sha256:" + hashlib.sha256(canonical_json(manifests).encode("utf-8")).hexdigest()
