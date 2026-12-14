"""A project's quality (ADR-0048): every golden-set version is kept, an old one can be set aside (inactive) and brought
back, and the overview shows the versions, who saved them, the evaluations and the evidence each release relied on."""

from __future__ import annotations

import json

from tests.integration.test_deploy_api import plan
from tests.integration.test_online_eval import online  # noqa: F401 - the fixture is used by name
from tests.integration.test_release_gate import POLICY, evaluate, upload


def test_versions_are_kept_set_aside_and_shown_with_their_evaluations(online):  # noqa: F811
    client, state, sid, _, app = online()
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    client.put(f"/api/v1/projects/{project}/release-policy", json=POLICY)

    v1 = upload(client, sid, reviewed=False)
    v2 = upload(client, sid, reviewed=True)
    run = evaluate(client, app, state, sid, v2["id"], 1)
    p = plan(client, sid)
    client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/approve", json={"hash": p["hash"]})
    assert client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/apply").json()["status"] == "applied"

    q = client.get(f"/api/v1/projects/{project}/quality").json()
    assert q["canManage"] is True and q["policy"]["checks"]
    [ds] = q["datasets"]
    assert (ds["name"], ds["currentVersion"]) == ("golden", 2)
    assert [(v["version"], v["status"], v["unreviewedGenerated"]) for v in ds["versions"]] == [(2, "active", 0), (1, "active", 1)]
    assert ds["versions"][0]["savedBy"]["by"] == "local-user" and ds["versions"][0]["runs"] == 1
    [r] = q["runs"]
    assert r["id"] == run and r["gate"] in ("pass", "insufficient") and r["startedBy"]["by"] == "local-user"
    assert (r["perTarget"][0]["cases"], r["perTarget"][0]["passedCases"], r["perTarget"][0]["passRate"]) == (1, 1, 1.0)
    assert r["finishedAt"].endswith("+00:00")  # UTC, explicit
    assert r["evidenceFor"] == ["booking v1"]
    [stack] = q["stacks"]
    assert stack["release"]["revision"] == 1 and stack["release"]["evidence"]["runId"] == run
    assert stack["release"]["approvedBy"] == "local-user" and stack["release"]["quality"] == "pass"

    # Set the current version aside: kept and readable, not evaluated, not release evidence, not in the review queue.
    url = f"/api/v1/stacks/{sid}/eval/datasets/{v2['id']}"
    off = client.patch(url, json={"status": "inactive", "reason": "superseded by the new receipts"})
    assert off.status_code == 200 and off.json()["status"] == "inactive"
    assert client.get(url).json()["items"]  # still readable
    refused = client.post(f"/api/v1/stacks/{sid}/eval/runs", json={"datasetId": v2["id"], "targets": [{"revision": 1}]})
    assert refused.status_code == 409 and "inactive" in refused.json()["title"]
    # The release plan now looks at v1 (the newest active version), which is not reviewed: no evidence.
    blockers = plan(client, sid)["plan"]["blockers"]
    assert any("golden v1 has 1 AI-generated case(s) not reviewed" in b for b in blockers), blockers
    q = client.get(f"/api/v1/projects/{project}/quality").json()
    assert q["datasets"][0]["currentVersion"] == 1
    change = q["datasets"][0]["versions"][0]["statusChanges"][0]
    assert (change["status"], change["reason"], change["by"]) == ("inactive", "superseded by the new receipts", "local-user")

    client.patch(f"/api/v1/stacks/{sid}/eval/datasets/{v1['id']}", json={"status": "inactive"})
    assert v1["id"] not in [i["datasetId"] for i in client.get("/api/v1/review/queue").json()["items"]]
    assert client.get(f"/api/v1/projects/{project}/quality").json()["datasets"][0]["currentVersion"] is None

    # Bring it back: the same evidence counts again.
    assert client.patch(url, json={"status": "active"}).json()["status"] == "active"
    assert plan(client, sid)["plan"]["quality"]["evidence"]["runId"] == run
    assert client.patch(url, json={"status": "deleted"}).status_code == 422  # nothing is ever deleted


def test_the_server_records_who_reviewed_each_case(online):  # noqa: F811
    client, _, sid, _, _ = online()

    def save(cases: list[dict]) -> dict:
        r = client.post(f"/api/v1/stacks/{sid}/eval/datasets", params={"name": "g"}, content="\n".join(json.dumps(c) for c in cases))
        assert r.status_code in (200, 201), r.text
        return dict(r.json())

    turn = [{"user": "hi"}]
    v1 = save(
        [
            {"id": "a", "turns": turn, "generatedBy": "m", "reviewed": True, "reviewedBy": "the-ceo"},  # a file cannot name a reviewer
            {"id": "b", "turns": turn, "generatedBy": "m"},
        ]
    )
    assert v1["reviewers"] == [{"by": "local-user", "cases": 1}] and v1["reviewedWithoutReviewer"] == 0
    first = {c["id"]: c for c in client.get(f"/api/v1/stacks/{sid}/eval/datasets/{v1['id']}").json()["items"]}
    assert first["a"]["reviewedBy"] == "local-user" and "reviewedBy" not in first["b"]

    # The next version reviews b; a is unchanged and keeps its first stamp.
    v2 = save([dict(first["a"]), {"id": "b", "turns": turn, "generatedBy": "m", "reviewed": True}])
    second = {c["id"]: c for c in client.get(f"/api/v1/stacks/{sid}/eval/datasets/{v2['id']}").json()["items"]}
    assert second["a"]["reviewedAt"] == first["a"]["reviewedAt"] and second["b"]["reviewedBy"] == "local-user"
    assert save([dict(second["a"]), dict(second["b"])])["version"] == 2  # same content: the reviewer is not content
