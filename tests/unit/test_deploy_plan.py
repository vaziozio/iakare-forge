"""Deployment plan (ADR-0028): deterministic, typed and ordered, no delete, blockers for unmet preconditions."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from iakare_core import deploy

MODEL = deploy.Dependency(
    "model", "llm", "model.gemini", {"provider": "gemini", "modelId": "gemini-3.5-flash-lite"}, ("secret://app/gemini",)
)
TOOLS = deploy.Dependency("toolkit", "booking", "toolkit.mcp", {"baseUrl": "http://127.0.0.1:8091/mcp", "allowedTools": ["book"]})
BASE = deploy.PlanInput(
    stack_id="s1",
    environment="local",
    revision=2,
    revision_hash="sha256:aa",
    registry_snapshot="sha256:rr",
    current_release=1,
    credentials_set=frozenset({"secret://app/gemini"}),
    dependencies=(TOOLS, MODEL),
    data_sent_to=("gemini",),
    write_tools=("booking.book",),
    limits={"deadlineMs": 30000},
)


def test_a_plan_is_deterministic_typed_and_ordered() -> None:
    plan = deploy.build(BASE)
    assert plan == deploy.build(replace(BASE, dependencies=(MODEL, TOOLS)))  # input order does not matter
    assert [op["type"] for op in plan["operations"]] == ["connect_existing", "connect_existing", "configure_local", "verify"]
    assert [op["step"] for op in plan["operations"]] == [1, 2, 3, 4]
    release = plan["operations"][2]
    assert (release["before"], release["after"]) == (1, 2) and "instead of v1" in release["changes"]
    assert plan["impact"]["deletes"] == "nothing" and plan["blockers"] == []
    assert plan["hash"] == deploy.plan_hash(plan) and plan["hash"].startswith("sha256:")


def test_an_unset_credential_blocks_and_a_change_says_why() -> None:
    blocked = deploy.build(replace(BASE, credentials_set=frozenset()))
    assert blocked["blockers"] == ["llm: credential secret://app/gemini is not set"]
    assert blocked["hash"] != deploy.build(BASE)["hash"]
    newer = deploy.build(replace(BASE, revision=3, revision_hash="sha256:bb"))
    assert deploy.changes(deploy.build(BASE), newer)[0].startswith("the version changed (2 → 3)")
    assert deploy.changes(deploy.build(BASE), deploy.build(BASE)) == []


def test_the_current_release_cannot_be_planned_again_and_unknown_environments_are_refused() -> None:
    assert deploy.build(replace(BASE, current_release=2))["blockers"] == ["v2 is already the release of local"]
    first = deploy.build(replace(BASE, current_release=None))
    assert "until now: the latest saved version" in first["operations"][-2]["changes"]
    with pytest.raises(ValueError, match="unknown environment"):
        deploy.build(replace(BASE, environment="prod"))


# --- quality evidence (ADR-0046) ------------------------------------------------------------------------------------

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
POLICY = deploy.ReleasePolicy.model_validate(
    {
        "checks": [
            {"metric": "passRate", "op": ">=", "value": 0.97, "minCases": 20},
            {"metric": "writesWithoutConfirmation", "op": "==", "value": 0},
        ]
    }
)


def evidence(passed: int, cases: int = 35, days_ago: int = 1) -> deploy.Evidence:
    summary = {
        "cases": cases,
        "passRate": {"numerator": passed, "denominator": cases, "value": passed / cases},
        "writesWithoutConfirmation": 0,
    }
    return deploy.Evidence("run-1", "ds-1", "golden", 2, "sha256:dd", "v2", NOW - timedelta(days=days_ago), summary)


def test_without_a_release_policy_quality_is_shown_as_not_required() -> None:
    q = deploy.build(BASE)["quality"]
    assert q["status"] == "not_required" and q["required"] is False and "no release policy" in q["notes"][0]


def test_a_policy_blocks_a_version_without_passing_fresh_evidence() -> None:
    with_policy = replace(BASE, release_policy=POLICY, now=NOW)
    missing = deploy.build(replace(with_policy, evidence_notes=("dataset golden v2 has 3 AI-generated case(s) not reviewed",)))
    assert missing["quality"]["status"] == "missing"
    assert missing["blockers"] == [
        "quality (missing): no qualifying evaluation of v2 (dataset golden v2 has 3 AI-generated case(s) not reviewed)"
    ]

    failing = deploy.build(replace(with_policy, evidence=evidence(33)))
    assert failing["quality"]["status"] == "fail" and failing["blockers"][0].startswith("quality (fail): passRate >= 0.97")
    assert [c["status"] for c in failing["quality"]["checks"]] == ["fail", "pass"]

    few = deploy.build(replace(with_policy, evidence=evidence(10, cases=10)))
    assert few["quality"]["status"] == "insufficient" and "10 case(s), the policy needs 20" in few["blockers"][0]

    old = deploy.build(replace(with_policy, evidence=evidence(35, days_ago=15)))
    assert old["quality"]["status"] == "stale" and "older than 14 days" in old["blockers"][0]

    ok = deploy.build(replace(with_policy, evidence=evidence(35)))
    assert ok["quality"]["status"] == "pass" and ok["blockers"] == []
    assert ok["quality"]["evidence"]["runId"] == "run-1" and ok["quality"]["evidence"]["dataset"]["version"] == 2
    # The evidence is part of what is approved: another evaluation is another plan.
    other = deploy.build(replace(with_policy, evidence=replace(evidence(35), run_id="run-2")))
    assert other["hash"] != ok["hash"] and deploy.changes(ok, other)[0].startswith("the quality evidence")


def test_an_override_releases_without_evidence_and_says_so() -> None:
    override = deploy.GateOverride(by="ana", reason="rollback after an incident")
    plan = deploy.build(replace(BASE, release_policy=POLICY, now=NOW, override=override))
    assert plan["blockers"] == [] and plan["quality"]["status"] == "missing"
    assert plan["quality"]["override"] == {"by": "ana", "reason": "rollback after an incident"}
    assert "released without passing evidence" in plan["quality"]["notes"][-1]
    assert plan["hash"] != deploy.build(replace(BASE, release_policy=POLICY, now=NOW))["hash"]


def test_a_release_check_names_no_target() -> None:
    with pytest.raises(ValueError, match="leave target out"):
        deploy.ReleasePolicy.model_validate({"checks": [{"metric": "passRate", "op": ">=", "value": 0.9, "target": "v2"}]})


def test_a_warn_only_policy_shows_the_verdict_without_blocking() -> None:
    warn = POLICY.model_copy(update={"mode": "warn"})
    plan = deploy.build(replace(BASE, release_policy=warn, now=NOW, evidence=evidence(33)))
    q = plan["quality"]
    assert plan["blockers"] == [] and q["status"] == "fail" and q["mode"] == "warn"
    assert q["notes"][-1].startswith("not blocking (the policy only warns): fail: passRate >= 0.97")
    assert plan["hash"] != deploy.build(replace(BASE, release_policy=POLICY, now=NOW, evidence=evidence(33)))["hash"]


def test_evidence_from_unreviewed_cases_says_so() -> None:
    allowed = POLICY.model_copy(update={"requireReviewedDataset": False})
    plan = deploy.build(replace(BASE, release_policy=allowed, now=NOW, evidence=replace(evidence(35), unreviewed_cases=35)))
    assert plan["blockers"] == [] and plan["quality"]["evidence"]["unreviewedCases"] == 35
    assert "35 AI-generated case(s) nobody reviewed" in plan["quality"]["notes"][0]
