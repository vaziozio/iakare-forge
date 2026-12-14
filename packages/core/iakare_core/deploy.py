"""Deployment plan (ADR-0028): a pure, deterministic function from a saved version and the observed context to typed,
ordered operations with an impact summary and a hash. The API gathers the inputs and runs the probes; nothing here
does I/O. A plan never deletes anything, and its only change is which saved version is the environment's release.

Quality evidence (ADR-0046): when the project has a release policy, the plan carries the version's latest qualifying
evaluation, gated again with the policy's checks, and a version without passing evidence cannot be approved.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from iakare_core.evaluation.report import Policy, gate
from iakare_core.ir.canonical import canonical_json

PLAN_VERSION = "deploy-v2"
APPROVAL_TTL_S = 3600
ENVIRONMENTS = ("local",)

DependencyKind = Literal["model", "embedding", "vector_index", "toolkit", "reranker"]
QualityStatus = Literal["pass", "fail", "insufficient", "missing", "stale", "not_required"]


class ReleasePolicy(BaseModel):
    """A project's bar for a release (ADR-0046), set by the project's admins, not by whoever runs an evaluation."""

    model_config = ConfigDict(extra="forbid")
    checks: list[Policy] = Field(min_length=1, max_length=20)
    maxEvidenceAgeDays: int = Field(default=14, ge=1, le=365)
    # block: a version without passing evidence cannot be approved. warn: the plan shows the same verdict and reasons,
    # and the approver decides (a team adopting the gate, or one that accepts the risk).
    mode: Literal["block", "warn"] = "block"
    # False: AI-generated cases nobody reviewed may be evidence; the plan then says how many there were.
    requireReviewedDataset: bool = True
    # design id -> the dataset name its evidence must come from; a design not listed may use any of its datasets.
    datasets: dict[
        Annotated[str, StringConstraints(min_length=1, max_length=64)], Annotated[str, StringConstraints(min_length=1, max_length=80)]
    ] = Field(default_factory=dict, max_length=200)

    @model_validator(mode="after")
    def _no_targets(self) -> ReleasePolicy:
        if any(c.target for c in self.checks):
            raise ValueError("a release check applies to the version being released: leave target out")
        return self


@dataclass(frozen=True)
class Evidence:
    """The latest qualifying evaluation of the version: finished, every case of the latest version of a fully
    reviewed dataset, and the version among its targets. `summary` is that target's metrics (evaluation.report)."""

    run_id: str
    dataset_id: str
    dataset_name: str
    dataset_version: int
    dataset_hash: str
    target: str
    evaluated_at: datetime
    summary: dict[str, Any]
    unreviewed_cases: int = 0  # AI-generated cases not reviewed; only with requireReviewedDataset false


@dataclass(frozen=True)
class GateOverride:
    """A release without passing evidence, named by a project admin with a reason. Recorded in the plan and its hash."""

    by: str
    reason: str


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
    release_policy: ReleasePolicy | None = None  # None: the project has no bar, quality is shown as not required
    evidence: Evidence | None = None
    evidence_notes: tuple[str, ...] = ()  # why no evaluation qualified, when evidence is None
    override: GateOverride | None = None
    now: datetime | None = None  # for the evidence's age; required with a policy


def quality(inp: PlanInput) -> tuple[dict[str, Any], list[str]]:
    """The plan's quality section and its blockers. Missing evidence never passes."""
    policy = inp.release_policy
    section: dict[str, Any] = {
        "required": policy is not None,
        "mode": policy.mode if policy else None,
        "policy": policy.model_dump(mode="json") if policy else None,
        "evidence": None,
        "checks": [],
        "notes": list(inp.evidence_notes),
        "override": {"by": inp.override.by, "reason": inp.override.reason} if inp.override else None,
    }
    status: QualityStatus
    ev = inp.evidence
    if ev is not None:
        valid_until = ev.evaluated_at + timedelta(days=policy.maxEvidenceAgeDays) if policy else None
        section["evidence"] = {
            "runId": ev.run_id,
            "dataset": {"id": ev.dataset_id, "name": ev.dataset_name, "version": ev.dataset_version, "hash": ev.dataset_hash},
            "target": ev.target,
            "cases": ev.summary.get("cases"),
            "unreviewedCases": ev.unreviewed_cases,
            "evaluatedAt": ev.evaluated_at.isoformat(),
            "validUntil": valid_until.isoformat() if valid_until else None,
        }
    if policy is None:
        status = "not_required"
        section["notes"].append("the project has no release policy: the version's evaluations are not checked")
    elif ev is None:
        status = "missing"
    else:
        if inp.now is None:
            raise ValueError("a release policy needs the current time to judge the evidence's age")
        result = gate({ev.target: ev.summary}, policy.checks, complete=True)
        section["checks"] = result["checks"]
        status = result["status"]
        if status == "pass" and inp.now > ev.evaluated_at + timedelta(days=policy.maxEvidenceAgeDays):
            status = "stale"
    section["status"] = status
    if ev is not None and ev.unreviewed_cases:
        section["notes"].append(f"the evidence includes {ev.unreviewed_cases} AI-generated case(s) nobody reviewed (the policy allows it)")
    blockers: list[str] = []
    if policy is not None and status != "pass":
        if status == "missing":
            why = "; ".join(inp.evidence_notes) or "no finished evaluation of this version on a reviewed dataset"
            reason = f"no qualifying evaluation of v{inp.revision} ({why})"
        elif status == "stale":
            reason = f"its evaluation is older than {policy.maxEvidenceAgeDays} days: evaluate v{inp.revision} again"
        else:
            failed = [c for c in section["checks"] if c["status"] != "pass"]
            reason = "; ".join(f"{c['metric']} {c['op']} {c['value']}: {c['reason']}" for c in failed) or status
        if inp.override is not None:
            section["notes"].append(f"released without passing evidence ({status}: {reason}), by {inp.override.by}")
        elif policy.mode == "warn":
            section["notes"].append(f"not blocking (the policy only warns): {status}: {reason}")
        else:
            blockers.append(f"quality ({status}): {reason}")
    return section, blockers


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
    quality_section, quality_blockers = quality(inp)
    blockers += quality_blockers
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
        "quality": quality_section,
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
        "quality": "the quality evidence or the release policy",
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
