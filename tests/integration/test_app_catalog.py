"""The runtime's app catalog (ADR-0047): a channel lists released apps only, with the session values each needs."""

from __future__ import annotations

from tests.integration.test_deploy_api import new_version, plan
from tests.integration.test_online_eval import QUESTION, VALUES, online  # noqa: F401 - the fixture is used by name


def test_a_channel_lists_released_apps_and_what_each_needs(online):  # noqa: F811
    client, _, sid, _, _ = online()
    assert client.get("/runtime/v1/apps").json()["items"] == []  # saved but never released: not offered to channels

    p = plan(client, sid)
    client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/approve", json={"hash": p["hash"]})
    assert client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/apply").json()["status"] == "applied"

    [app] = client.get("/runtime/v1/apps").json()["items"]
    assert (app["id"], app["name"], app["revision"], app["runnable"]) == (sid, "booking", 1, True)
    assert app["releasedAt"].endswith("+00:00")  # UTC, explicit
    assert app["invokeUrl"] == f"/runtime/v1/apps/{sid}/invoke"
    needs = {v["name"]: v for v in app["sessionValues"]}
    assert set(needs) == {"customer_name", "customer_phone"} and all(v["required"] for v in needs.values())
    assert any("argument customer_phone" in u for u in needs["customer_phone"]["usedBy"])
    assert any(t.endswith(".book") for t in app["confirmTools"])

    # A version saved after the release is not what the channel gets until it is released.
    new_version(client, sid)
    assert client.get("/runtime/v1/apps").json()["items"][0]["revision"] == 1
    answer = client.post(app["invokeUrl"], json={"question": QUESTION, "sessionValues": VALUES}).json()
    assert answer["revision"] == 1

    # An inactive project's apps are hidden from channels (ADR-0036).
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    client.patch(f"/api/v1/projects/{project}", json={"status": "inactive"})
    assert client.get("/runtime/v1/apps").json()["items"] == []
