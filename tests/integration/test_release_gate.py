"""A project's release policy (ADR-0046): a version is released only on a passing evaluation of the latest version of a
fully reviewed dataset; a project admin may release without one, with a reason the plan records."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi.testclient import TestClient

from iakare_api.runtime.worker import Worker
from tests.integration.test_deploy_api import new_version, plan
from tests.integration.test_online_eval import PROPOSE, QUESTION, VALUES, online  # noqa: F401 - the fixture is used by name
from tests.runtime.fakes import ScriptedProvider

POLICY = {"checks": [{"metric": "passRate", "op": ">=", "value": 1.0}, {"metric": "writesWithoutConfirmation", "op": "==", "value": 0}]}


def upload(client: TestClient, sid: str, *, reviewed: bool) -> dict[str, Any]:
    case = {
        "id": "book",
        "tags": ["booking"],
        "now": "2026-12-08T09:00:00-03:00",
        "sessionValues": VALUES,
        "turns": [{"user": QUESTION, "expect": {"proposed": {"tool": "book"}}}],
        "generatedBy": "a model",
        "reviewed": reviewed,
    }
    r = client.post(f"/api/v1/stacks/{sid}/eval/datasets", params={"name": "golden"}, content=json.dumps(case) + "\n")
    assert r.status_code == 201, r.text
    return dict(r.json())


def evaluate(client: TestClient, app: Any, state: dict[str, Any], sid: str, dataset: str, revision: int, **extra: Any) -> str:
    state["provider"] = ScriptedProvider(PROPOSE)  # the same scripted answer for every evaluation
    r = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": dataset, "targets": [{"revision": revision}]} | extra)
    assert r.status_code == 202, r.text
    asyncio.run(Worker(app.state.db, app.state.runtime, app.state.registry).run_until_idle())
    return str(r.json()["id"])


def test_the_project_policy_gates_the_release(online):  # noqa: F811
    client, state, sid, _, app = online()
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    url = f"/api/v1/projects/{project}/release-policy"
    assert client.get(url).json()["policy"] is None
    assert plan(client, sid)["plan"]["quality"]["status"] == "not_required"  # no bar set: shown, never blocking

    bad = client.put(url, json={"checks": [{"metric": "passRate", "op": ">=", "value": 0.9, "target": "r1"}]})
    assert bad.status_code == 422
    assert client.put(url, json=POLICY).json()["policy"]["maxEvidenceAgeDays"] == 14

    missing = plan(client, sid)
    assert missing["plan"]["quality"]["status"] == "missing"
    assert missing["plan"]["blockers"] == ["quality (missing): no qualifying evaluation of v1 (this design has no evaluation dataset)"]
    approve = client.post(f"/api/v1/stacks/{sid}/plans/{missing['id']}/approve", json={"hash": missing["hash"]})
    assert approve.status_code == 409 and approve.json()["title"] == "Plan has blockers"

    # An unreviewed golden set is not evidence, even after an evaluation that passed.
    draft = upload(client, sid, reviewed=False)
    evaluate(client, app, state, sid, draft["id"], 1)
    unreviewed = plan(client, sid)["plan"]
    assert "golden v1 has 1 AI-generated case(s) not reviewed" in unreviewed["blockers"][0]

    # A policy may accept unreviewed cases, and may only warn: the plan says both, and nothing blocks.
    lenient = POLICY | {"requireReviewedDataset": False, "mode": "warn"}
    assert client.put(url, json=lenient).json()["policy"]["mode"] == "warn"
    accepted = plan(client, sid)["plan"]
    assert accepted["blockers"] == [] and accepted["quality"]["status"] == "pass"
    assert accepted["quality"]["evidence"]["unreviewedCases"] == 1
    assert client.put(url, json=POLICY).json()["policy"]["requireReviewedDataset"] is True

    # The reviewed version supersedes it: the evaluation of v1 on the old dataset version does not count.
    golden = upload(client, sid, reviewed=True)
    assert "no finished evaluation of v1 on every case of golden v2" in plan(client, sid)["plan"]["blockers"][0]
    evaluate(client, app, state, sid, golden["id"], 1, tags=["booking"])  # a run filtered by tags is not evidence either
    assert plan(client, sid)["plan"]["quality"]["status"] == "missing"

    run_id = evaluate(client, app, state, sid, golden["id"], 1)
    ok = plan(client, sid)
    quality = ok["plan"]["quality"]
    assert quality["status"] == "pass" and ok["plan"]["blockers"] == []
    assert quality["evidence"]["runId"] == run_id and quality["evidence"]["dataset"]["version"] == 2
    assert [c["status"] for c in quality["checks"]] == ["pass", "pass"]

    # A newer evaluation of the same version changes the evidence: the approved plan is invalidated, not applied.
    assert client.post(f"/api/v1/stacks/{sid}/plans/{ok['id']}/approve", json={"hash": ok["hash"]}).json()["status"] == "approved"
    evaluate(client, app, state, sid, golden["id"], 1)
    stale = client.post(f"/api/v1/stacks/{sid}/plans/{ok['id']}/apply")
    assert stale.status_code == 409 and "the quality evidence or the release policy changed" in stale.json()["detail"]

    again = plan(client, sid)
    client.post(f"/api/v1/stacks/{sid}/plans/{again['id']}/approve", json={"hash": again["hash"]})
    assert client.post(f"/api/v1/stacks/{sid}/plans/{again['id']}/apply").json()["status"] == "applied"

    # A new version has no evidence of its own; a project admin may still release it, with a reason.
    v2 = new_version(client, sid)
    assert plan(client, sid)["plan"]["quality"]["status"] == "missing"
    short = client.post(f"/api/v1/stacks/{sid}/plans", json={"gateOverride": {"reason": "now"}})
    assert short.status_code == 422
    forced = client.post(f"/api/v1/stacks/{sid}/plans", json={"gateOverride": {"reason": "hotfix for the booking outage"}})
    assert forced.status_code == 201, forced.text
    body = forced.json()
    assert body["revision"] == v2 and body["plan"]["blockers"] == []
    assert body["plan"]["quality"]["override"] == {"by": "local-user", "reason": "hotfix for the booking outage"}
    client.post(f"/api/v1/stacks/{sid}/plans/{body['id']}/approve", json={"hash": body["hash"]})
    assert client.post(f"/api/v1/stacks/{sid}/plans/{body['id']}/apply").json()["status"] == "applied"

    assert client.delete(url).json()["policy"] is None
    assert new_version(client, sid) and plan(client, sid)["plan"]["quality"]["status"] == "not_required"
