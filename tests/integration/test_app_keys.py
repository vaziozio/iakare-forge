"""Application keys (ADR-0051, ADR-0032 phase A3): shown once, stored as a hash, one design, /runtime/v1 only,
anonymous unless the key may name the end user, a confirmation decided only by the credential and end user that
proposed it, revoked and expired keys refused, a rate per minute."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from iakare_api import app_keys
from iakare_api.errors import ProblemError
from iakare_api.main import create_app
from iakare_api.models import AppKey, AppKeyUsage, AuditEvent, Run, utcnow
from iakare_runtime.providers.base import Completion
from tests.integration.loopback import LOOPBACK
from tests.integration.test_actions_api import DONE, PROPOSE, booking_rt  # noqa: F401 - the fixture is used by name
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_agent_actions import VALUES, booking_stack


def new_key(client: TestClient, sid: str, **body: Any) -> dict[str, Any]:
    r = client.post(f"/api/v1/stacks/{sid}/app-keys", json={"name": "site"} | body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def as_key(key: str, principal: str | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"} | ({"X-Iakare-Principal": principal} if principal else {})


def test_a_key_is_shown_once_and_runs_its_app_as_anonymous(booking_rt):  # noqa: F811
    client, _, sid, _, app = booking_rt
    created = new_key(client, sid)
    key = created["key"]
    assert key.startswith("iak_") and created["status"] == "active" and created["assertPrincipal"] is False
    [listed] = client.get(f"/api/v1/stacks/{sid}/app-keys").json()["items"]
    assert "key" not in listed and key not in str(listed) and listed["prefix"] == key[: len("iak_") + 12] + "_…"

    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "amanhã 10h", "sessionValues": VALUES}, headers=as_key(key))
    assert r.status_code == 200, r.text
    assert r.json()["principal"] == "anonymous"
    with app.state.db.tenant("local") as s:
        row = s.scalar(select(AppKey))
        assert row is not None and row.key_hash != key and len(row.key_hash) == 64 and row.last_used_at is not None
        run = s.scalar(select(Run).where(Run.id == r.json()["runId"]))
        assert run is not None and run.app_key_id == created["id"]
        actions = [e.action for e in s.scalars(select(AuditEvent).where(AuditEvent.target_id == created["id"]))]
    assert actions == ["app_key.create"]
    assert client.get(f"/api/v1/stacks/{sid}/app-keys").json()["items"][0]["requests24h"] == 1

    # A key cannot name the end user unless it was created to.
    named = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "oi"}, headers=as_key(key, "ana"))
    assert named.status_code == 403 and "assertPrincipal" in named.json()["detail"]


def test_a_key_reaches_only_its_app_on_the_runtime(booking_rt):  # noqa: F811
    client, _, sid, _, _ = booking_rt
    key = new_key(client, sid)["key"]
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    doc = booking_stack().model_dump(mode="json", exclude_none=True)
    other = client.post("/api/v1/stacks", json={"projectId": project, "name": "other", "document": doc}).json()["id"]
    client.post(f"/api/v1/stacks/{other}/revisions", json={"message": "other"})

    assert client.post(f"/runtime/v1/apps/{other}/invoke", json={"question": "oi"}, headers=as_key(key)).status_code == 404
    for path in (f"/api/v1/stacks/{sid}", "/api/v1/projects", f"/api/v1/stacks/{sid}/app-keys"):
        r = client.get(path, headers=as_key(key))
        assert r.status_code == 403 and "only on /runtime/v1" in r.json()["detail"], path
    assert client.get("/runtime/v1/apps", headers=as_key(key)).status_code == 200


def test_revoked_expired_and_forged_keys_are_refused(booking_rt):  # noqa: F811
    client, _, sid, _, app = booking_rt
    revoked, expired = new_key(client, sid, name="old"), new_key(client, sid, name="temp", expiresInDays=1)
    assert client.delete(f"/api/v1/stacks/{sid}/app-keys/{revoked['id']}").json()["status"] == "revoked"
    with app.state.db.tenant("local") as s:
        s.execute(update(AppKey).where(AppKey.id == expired["id"]).values(expires_at=utcnow() - timedelta(minutes=1)))
        s.commit()
    forged = revoked["key"][:-4] + "AAAA"
    for key in (revoked["key"], expired["key"], forged, "iak_short", "iak_" + "0" * 12 + "_nope"):
        r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "oi"}, headers=as_key(key))
        assert r.status_code == 401 and r.json()["title"] == "Invalid key", key
    states = {k["id"]: k["status"] for k in client.get(f"/api/v1/stacks/{sid}/app-keys").json()["items"]}
    assert states == {revoked["id"]: "revoked", expired["id"]: "expired"}


def test_only_the_credential_and_end_user_that_proposed_an_action_decide_it(booking_rt):  # noqa: F811
    client, state, sid, bookings, _ = booking_rt
    backend = new_key(client, sid, name="backend", assertPrincipal=True)["key"]
    other = new_key(client, sid, name="other", assertPrincipal=True)["key"]
    url = f"/runtime/v1/apps/{sid}/invoke"
    first = client.post(url, json={"question": "amanhã 10h", "sessionValues": VALUES}, headers=as_key(backend, "ana")).json()
    assert first["principal"] == "ana"
    session_id, action_id = first["sessionId"], first["pendingAction"]["id"]

    def decide(headers: dict[str, str]) -> dict[str, Any]:
        state["provider"] = ScriptedProvider(DONE)
        body = {"question": "Confirmar", "sessionId": session_id, "decision": {"actionId": action_id, "approve": True}}
        r = client.post(url, json=body, headers=headers)
        assert r.status_code == 200, r.text
        return dict(r.json())

    # Another key, the same key for another end user, and the studio: as if the action did not exist.
    for headers in (as_key(other, "ana"), as_key(backend, "bruno"), {}):
        assert decide(headers)["action"]["status"] == "refused" and bookings() == []
    assert decide(as_key(backend, "ana"))["action"]["status"] == "executed" and len(bookings()) == 1


def test_requests_per_minute_are_limited_per_key(booking_rt):  # noqa: F811
    client, state, sid, _, _ = booking_rt
    key = new_key(client, sid, ratePerMinute=2)["key"]
    codes = []
    for _ in range(3):
        state["provider"] = ScriptedProvider([Completion("Oi!", "fake-chat", 9, 3)])
        codes.append(client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "oi"}, headers=as_key(key)))
    assert [r.status_code for r in codes] == [200, 200, 429]
    assert int(codes[-1].headers["Retry-After"]) >= 1
    assert client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "oi"}).status_code != 429  # not the studio


def test_the_rate_is_shared_by_every_api_replica(booking_rt):  # noqa: F811
    """ADR-0057: two API processes on one database count against the same limit, not one limit each."""
    client, _, sid, _, app = booking_rt
    key = new_key(client, sid, ratePerMinute=4)["key"]
    other = create_app(app.state.settings)  # a second replica: its own process state, the same database
    replicas = [TestClient(app, client=LOOPBACK), TestClient(other, client=LOOPBACK)]
    codes = [replicas[i % 2].get("/runtime/v1/apps", headers=as_key(key)).status_code for i in range(6)]
    assert codes[:4] == [200, 200, 200, 200] and codes[4:] == [429, 429]
    other.state.db.engine.dispose()


def test_the_window_slides_over_the_previous_minute(booking_rt):  # noqa: F811
    """The previous minute still counts for the part of it inside the last 60 seconds; a refused request is not counted."""
    client, _, sid, _, app = booking_rt
    key_id = new_key(client, sid, ratePerMinute=4)["id"]
    start = 1_800_000_000.0  # a minute boundary (divisible by 60)
    with app.state.db.auth() as s:
        for _ in range(4):
            app_keys.check_rate(s, key_id, 4, now=start + 50)  # 4 requests late in minute m
        with pytest.raises(ProblemError) as refused:
            app_keys.check_rate(s, key_id, 4, now=start + 59)
        assert refused.value.status == 429 and refused.value.headers["Retry-After"] == "1"
        # 15 s into the next minute, 3/4 of the previous one is still in the window: 3 + 1 = 4 fits, a fifth does not.
        app_keys.check_rate(s, key_id, 4, now=start + 75)
        with pytest.raises(ProblemError) as again:
            app_keys.check_rate(s, key_id, 4, now=start + 75)
        assert int(again.value.headers["Retry-After"]) == 15  # when the previous minute's share has shrunk to 2
        app_keys.check_rate(s, key_id, 4, now=start + 115)  # a twelfth of the old 4 left: 0.3 + 2 fits
        rows = s.execute(select(AppKeyUsage.minute, AppKeyUsage.count).where(AppKeyUsage.key_id == key_id)).all()
        assert sorted(rows) == [(int(start // 60), 4), (int(start // 60) + 1, 2)]
        assert app_keys.purge_usage(s, now=start + 150) == 1  # minute m is no longer in any window


def test_concurrent_requests_never_pass_the_limit_together(booking_rt):  # noqa: F811
    """Simultaneous checks from many threads (as from several replicas): the atomic increment lets exactly the rate in."""
    client, _, sid, _, app = booking_rt
    key_id = new_key(client, sid, ratePerMinute=10)["id"]
    now = 1_800_000_030.0

    def one(_: int) -> bool:
        with app.state.db.auth() as s:
            try:
                app_keys.check_rate(s, key_id, 10, now=now)
                return True
            except ProblemError:
                return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        allowed = list(pool.map(one, range(40)))
    assert sum(allowed) == 10
