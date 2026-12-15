"""A conversation belongs to the credential and end user that started it, and *Ask as* is on record (ADR-0052)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from iakare_api.models import AuditEvent, Run, SessionTurn, SessionValue
from iakare_runtime.providers.base import Completion
from tests.integration.test_actions_api import booking_rt  # noqa: F401 - the fixture is used by name
from tests.integration.test_app_keys import as_key, new_key
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_agent_actions import VALUES, booking_stack

REPLY = [Completion("Certo.", "fake-chat", 9, 3)]


def _with_memory(client: Any, sid: str) -> str:
    project = client.get(f"/api/v1/stacks/{sid}").json()["projectId"]
    doc = booking_stack().model_dump(mode="json", exclude_none=True)
    agent = next(n["id"] for n in doc["nodes"] if n["componentRef"].startswith("agent."))
    doc["nodes"].append({"id": "mem", "componentRef": "memory.session@0.1.0", "config": {}})
    doc["edges"].append(
        {"id": "e-mem", "kind": "dependency", "source": {"node": "mem", "port": "store"}, "target": {"node": agent, "port": "memory"}}
    )
    mid = client.post("/api/v1/stacks", json={"projectId": project, "name": "with-memory", "document": doc}).json()["id"]
    assert client.post(f"/api/v1/stacks/{mid}/revisions", json={"message": "memory"}).status_code in (200, 201)
    return str(mid)


def test_another_end_user_or_credential_with_the_same_session_id_sees_nothing(booking_rt):  # noqa: F811
    client, state, sid, _, app = booking_rt
    mid = _with_memory(client, sid)
    key = new_key(client, mid, assertPrincipal=True)["key"]
    url = f"/runtime/v1/apps/{mid}/invoke"

    def ask(headers: dict[str, str], **body: Any) -> tuple[dict[str, Any], ScriptedProvider]:
        provider = ScriptedProvider(REPLY)
        state["provider"] = provider
        r = client.post(url, json={"question": "oi"} | body, headers=headers)
        assert r.status_code == 200, r.text
        return dict(r.json()), provider

    first, _ = ask(as_key(key, "ana"), question="meu nome é Ana, quero manicure", sessionValues=VALUES)
    session_id = first["sessionId"]
    _, own = ask(as_key(key, "ana"), sessionId=session_id)
    assert any("meu nome é Ana" in m.content for m in own.requests[0].messages)  # ana's memory, for ana

    for headers in (as_key(key, "bruno"), {"X-Iakare-Principal": "ana"}):  # another end user; the studio, no key
        _, other = ask(headers, sessionId=session_id)
        assert not any("meu nome é Ana" in m.content for m in other.requests[0].messages), headers

    with app.state.db.tenant("local") as s:
        owners = {r.owner for r in s.scalars(select(SessionValue).where(SessionValue.session_id == session_id))}
        turns = {r.owner for r in s.scalars(select(SessionTurn).where(SessionTurn.session_id == session_id))}
    assert owners == {f"app-key:{_key_id(client, mid)}|ana"}
    assert len(turns) == 3  # ana's, bruno's and the studio's turns, never mixed

    # Deleting is per owner too: bruno deletes his own turns, not ana's.
    gone = client.delete(f"/runtime/v1/apps/{mid}/sessions/{session_id}", headers=as_key(key, "bruno")).json()
    assert gone["deleted"]["values"] == 0 and gone["deleted"]["turns"] == 2
    _, again = ask(as_key(key, "ana"), sessionId=session_id)
    assert any("meu nome é Ana" in m.content for m in again.requests[0].messages)


def _key_id(client: Any, sid: str) -> str:
    return str(client.get(f"/api/v1/stacks/{sid}/app-keys").json()["items"][0]["id"])


def test_ask_as_is_recorded_on_the_run_and_in_the_audit_log(booking_rt):  # noqa: F811
    client, state, sid, _, app = booking_rt
    url = f"/runtime/v1/apps/{sid}/invoke"
    state["provider"] = ScriptedProvider(REPLY)
    as_ana = client.post(url, json={"question": "oi"}, headers={"X-Iakare-Principal": "ana"}).json()
    state["provider"] = ScriptedProvider(REPLY)
    as_self = client.post(url, json={"question": "oi"}).json()
    key = new_key(client, sid, assertPrincipal=True)
    state["provider"] = ScriptedProvider(REPLY)
    by_key = client.post(url, json={"question": "oi"}, headers=as_key(key["key"], "ana")).json()

    detail = {r: client.get(f"/api/v1/stacks/{sid}/runs/{r}").json() for r in (as_ana["runId"], as_self["runId"], by_key["runId"])}
    assert (detail[as_ana["runId"]]["principal"], detail[as_ana["runId"]]["impersonatedBy"]) == ("ana", "local-user")
    assert detail[as_self["runId"]]["impersonatedBy"] is None
    # An application key's end user is the key's claim, recorded with the key, not as the studio's Ask as.
    assert (detail[by_key["runId"]]["impersonatedBy"], detail[by_key["runId"]]["appKeyId"]) == (None, key["id"])
    listed = {r["id"]: r for r in client.get(f"/api/v1/stacks/{sid}/runs").json()["items"]}
    assert listed[as_ana["runId"]]["impersonatedBy"] == "local-user"

    with app.state.db.tenant("local") as s:
        events = s.scalars(select(AuditEvent).where(AuditEvent.action == "run.ask_as")).all()
        run = s.get(Run, as_ana["runId"])
    assert [(e.target_id, e.actor, e.detail["principal"]) for e in events] == [(as_ana["runId"], "local-user", "ana")]
    assert run is not None and run.impersonated_by == "local-user"
