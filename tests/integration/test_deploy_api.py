"""Plan → approve the exact hash → apply → verify a local release (ADR-0028), against the API with the in-process MCP
booking server and TEST-ONLY providers. The only change ever applied is which saved version is the release."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from tests.integration.test_online_eval import QUESTION, VALUES, online  # noqa: F401 - the fixture is used by name
from tests.integration.test_runtime_api import KEY_REF


def new_version(client: TestClient, sid: str) -> int:
    doc = client.get(f"/api/v1/stacks/{sid}").json()["draft"]
    agent = next(n for n in doc["nodes"] if n["componentRef"].startswith("agent."))
    agent["config"]["maxSteps"] = int(agent["config"].get("maxSteps") or 6) + 1
    etag = client.get(f"/api/v1/stacks/{sid}").headers["ETag"]
    assert client.put(f"/api/v1/stacks/{sid}/draft", json={"document": doc}, headers={"If-Match": etag}).status_code == 200
    r = client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "next"})
    assert r.status_code == 201, r.text
    return int(r.json()["revision"])


def plan(client: TestClient, sid: str, revision: int | None = None) -> dict[str, Any]:
    r = client.post(f"/api/v1/stacks/{sid}/plans", json={"revision": revision} if revision else {})
    assert r.status_code == 201, r.text
    return dict(r.json())


def invoke(client: TestClient, sid: str, **extra: Any) -> dict[str, Any]:
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": QUESTION, "sessionValues": VALUES} | extra)
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_plan_approve_apply_and_the_release_serves_requests(online):  # noqa: F811
    client, _, sid, _, _ = online()
    assert client.get(f"/api/v1/stacks/{sid}/release").json()["release"] is None

    p = plan(client, sid)
    body = p["plan"]
    assert p["status"] == "planned" and p["revision"] == 1 and body["blockers"] == []
    assert [op["type"] for op in body["operations"]][-2:] == ["configure_local", "verify"]
    assert {op["target"] for op in body["operations"] if op["type"] == "connect_existing"} >= {"model", "toolkit"}
    assert body["impact"]["deletes"] == "nothing" and "tools.book" in body["impact"]["writeToolsWithConfirmation"]

    url = f"/api/v1/stacks/{sid}/plans/{p['id']}"
    assert client.post(f"{url}/apply").status_code == 409  # not approved
    wrong = client.post(f"{url}/approve", json={"hash": "sha256:" + "0" * 64})
    assert wrong.status_code == 409 and wrong.json()["title"] == "Hash mismatch"
    # The approver is the signed-in user (ADR-0032); a header naming someone else is not who approved.
    ok = client.post(f"{url}/approve", json={"hash": p["hash"]}, headers={"X-Iakare-Principal": "ops-lead"})
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and ok.json()["approvedBy"] == "local-user"

    op = client.post(f"{url}/apply").json()
    assert op["status"] == "applied", op
    assert [s["type"] for s in op["steps"]][-2:] == ["configure_local", "verify"]
    assert all(c["status"] == "ok" for c in op["steps"][-1]["checks"]), op["steps"][-1]
    assert client.post(f"{url}/apply").json()["id"] == op["id"]  # idempotent: one operation per plan
    assert client.get(f"/api/v1/stacks/{sid}/release").json()["release"]["revision"] == 1

    # A newer saved version does not change what requests get until it is planned, approved and applied.
    v2 = new_version(client, sid)
    assert invoke(client, sid)["revision"] == 1
    assert invoke(client, sid, revision=v2)["revision"] == v2  # naming a version still works (Run panel)
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()
    assert status["revision"] == v2 and status["release"] == {"revision": 1, "status": "applied"}

    p2 = plan(client, sid)
    assert p2["revision"] == v2 and p2["plan"]["operations"][-2]["before"] == 1
    client.post(f"/api/v1/stacks/{sid}/plans/{p2['id']}/approve", json={"hash": p2["hash"]})
    op2 = client.post(f"/api/v1/stacks/{sid}/plans/{p2['id']}/apply").json()
    assert op2["status"] == "applied" and (op2["beforeRevision"], op2["afterRevision"]) == (1, v2)
    assert invoke(client, sid)["revision"] == v2
    assert plan(client, sid)["plan"]["blockers"] == [f"v{v2} is already the release of local"]


def test_a_changed_state_invalidates_the_approval_and_a_failed_check_keeps_the_release(online):  # noqa: F811
    client, _, sid, _, app = online()
    first = plan(client, sid)
    client.post(f"/api/v1/stacks/{sid}/plans/{first['id']}/approve", json={"hash": first["hash"]})
    assert client.post(f"/api/v1/stacks/{sid}/plans/{first['id']}/apply").json()["status"] == "applied"

    v2 = new_version(client, sid)
    stale = plan(client, sid, v2)
    assert client.delete("/api/v1/secrets", params={"ref": KEY_REF}).status_code == 204  # the state moved on
    r = client.post(f"/api/v1/stacks/{sid}/plans/{stale['id']}/approve", json={"hash": stale["hash"]})
    assert r.status_code == 409 and r.json()["title"] == "Plan invalidated" and r.json()["reasons"]
    assert client.get(f"/api/v1/stacks/{sid}/plans/{stale['id']}").json()["status"] == "invalidated"
    blocked = plan(client, sid, v2)
    assert any("is not set" in b for b in blocked["plan"]["blockers"])
    assert client.post(f"/api/v1/stacks/{sid}/plans/{blocked['id']}/approve", json={"hash": blocked["hash"]}).status_code == 409

    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": "test-only-value"})
    p = plan(client, sid, v2)
    client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/approve", json={"hash": p["hash"]})

    def unreachable(*_: Any) -> Any:
        raise RuntimeFailure(ErrorCode.unavailable, "booking: MCP server not reachable")

    app.state.runtime.toolkit_factory = unreachable
    op = client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/apply").json()
    assert op["status"] == "failed"
    assert any(s["status"] == "failed" and "not reachable" in s["detail"] for s in op["steps"])
    assert op["steps"][-1]["type"] == "configure_local" and op["steps"][-1]["status"] == "skipped"
    assert client.get(f"/api/v1/stacks/{sid}/release").json()["release"]["revision"] == 1  # unchanged


def test_the_cli_plans_and_applies_with_the_exact_hash(online):  # noqa: F811
    import argparse

    from iakare_core.deploy_cli import cmd_apply, cmd_plan, cmd_verify
    from iakare_core.eval_cli import Api, ApiError

    client, _, sid, _, _ = online()

    def transport(method: str, url: str, body: bytes | None, ctype: str | None, extra: dict[str, str]) -> tuple[int, bytes]:
        headers = ({"Content-Type": ctype} if ctype else {}) | extra
        r = client.request(method, url.replace("http://testserver", ""), content=body, headers=headers)
        return r.status_code, r.content

    api = Api("http://testserver", transport)
    lines: list[str] = []
    assert cmd_plan(argparse.Namespace(stack=sid, revision=None), api, lines.append) == 0
    plan_id = next(line.split()[1] for line in lines if line.startswith("plan "))
    plan_hash = next(line.split()[1] for line in lines if line.startswith("hash "))
    try:
        cmd_apply(argparse.Namespace(stack=sid, plan=plan_id, hash="sha256:" + "1" * 64), api, lines.append)
        raise AssertionError("a wrong hash must be refused")
    except ApiError as exc:
        assert "Hash mismatch" in str(exc)
    lines.clear()
    assert cmd_apply(argparse.Namespace(stack=sid, plan=plan_id, hash=plan_hash), api, lines.append) == 0
    assert lines[0].endswith("applied (v- -> v1)")
    op_id = lines[0].split()[1].rstrip(":")
    assert cmd_verify(argparse.Namespace(stack=sid, operation=op_id), api, lines.append) == 0
