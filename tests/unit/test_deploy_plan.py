"""Deployment plan (ADR-0028): deterministic, typed and ordered, no delete, blockers for unmet preconditions."""

from __future__ import annotations

from dataclasses import replace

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
