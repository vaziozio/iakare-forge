"""Long-term memory per customer through the API (ADR-0041): a confirmed fact is stored keyed by a hash of the
customer id, read in the customer's next conversation, listed and erased on the data subject's request (audited
without the id), invisible to evaluation runs, and removed by the retention purge once expired. The model is a
TEST-ONLY script."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.models import AuditEvent, CustomerFact, Stack, utcnow
from iakare_api.runtime import facts
from iakare_runtime import longterm
from iakare_runtime.providers.base import Completion, ToolCall
from tests.integration.loopback import LOOPBACK
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE
from tests.runtime.fakes import ScriptedProvider
from tests.runtime.test_longterm import FACT, stack

CUSTOMER = "cli-ana-0001"
PROPOSE = [
    Completion("", "fake-chat", 9, 3, tool_calls=(ToolCall("m1", longterm.TOOL, {"fact": FACT}),)),
    Completion("Posso guardar?", "fake-chat", 9, 3),
]


@pytest.fixture
def ltm(db_url):
    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    state: dict[str, Any] = {"provider": ScriptedProvider(PROPOSE)}
    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: state["provider"]
    client = TestClient(app, client=LOOPBACK)
    project = client.post("/api/v1/projects", json={"name": "memory"}).json()
    doc = stack().model_dump(mode="json", exclude_none=True)
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "memory", "document": doc}).json()["id"]
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "memory"}).status_code in (200, 201)
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    yield client, state, sid, app
    app.state.db.engine.dispose()


def _rows(app: Any) -> list[CustomerFact]:
    with app.state.db.tenant("local") as s:
        return list(s.scalars(select(CustomerFact)))


def test_confirmed_fact_is_stored_pseudonymously_read_later_listed_and_erased(ltm):
    client, state, sid, app = ltm
    values = {"customer_id": CUSTOMER}
    first = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "lembra que prefiro à tarde", "sessionValues": values}).json()
    assert first["pendingAction"]["tool"] == longterm.TOOL and _rows(app) == []
    state["provider"] = ScriptedProvider([Completion("Guardado.", "fake-chat", 9, 3)])
    done = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "sim", "sessionId": first["sessionId"]}).json()
    assert done["action"]["status"] == "executed"
    (row,) = _rows(app)
    assert row.text is None and row.ciphertext and FACT.encode() not in row.ciphertext  # sealed at rest (ADR-0043)
    assert CUSTOMER not in row.subject_hash and len(row.subject_hash) == 64
    assert row.expires_at.replace(tzinfo=None) - row.created_at.replace(tzinfo=None) == timedelta(days=180)

    later = ScriptedProvider([Completion("Claro.", "fake-chat", 9, 3)])
    state["provider"] = later
    client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "quando entregam?", "sessionValues": values})
    assert FACT in later.requests[0].system

    listed = client.get(f"/runtime/v1/apps/{sid}/customers/{CUSTOMER}/facts").json()["items"]
    assert [f["text"] for f in listed] == [FACT]
    assert client.get(f"/runtime/v1/apps/{sid}/customers/someone-else/facts").json()["items"] == []
    assert client.delete(f"/runtime/v1/apps/{sid}/customers/someone-else/facts/{listed[0]['id']}").status_code == 404

    assert client.delete(f"/runtime/v1/apps/{sid}/customers/{CUSTOMER}/facts").json() == {"deleted": 1}
    assert _rows(app) == []
    with app.state.db.tenant("local") as s:
        events = list(s.scalars(select(AuditEvent).where(AuditEvent.action == "memory.erase")))
    assert len(events) == 1 and CUSTOMER not in str(events[0].target_id) + str(events[0].detail)

    # Deleting a conversation does not touch long-term memory: only the customer's erasure does.
    client.delete(f"/runtime/v1/apps/{sid}/sessions/{first['sessionId']}")


def test_evaluation_runs_never_see_a_customers_facts(ltm):
    _client, _state, sid, app = ltm
    with app.state.db.tenant("local") as s:
        st = s.get(Stack, sid)
        assert st is not None
        facts.DbFacts(s, st, app.state.runtime.session_key).add(CUSTOMER, FACT, utcnow(), 30)
        assert [f.text for f in facts.DbFacts(s, st, app.state.runtime.session_key, facts.EVAL).facts(CUSTOMER, utcnow())] == []
        assert [f.text for f in facts.DbFacts(s, st, app.state.runtime.session_key).facts(CUSTOMER, utcnow())] == [FACT]


def test_the_retention_purge_removes_expired_facts(ltm):
    _client, _state, sid, app = ltm
    with app.state.db.tenant("local") as s:
        st = s.get(Stack, sid)
        assert st is not None
        store = facts.DbFacts(s, st, app.state.runtime.session_key)
        store.add(CUSTOMER, "Antigo.", utcnow() - timedelta(days=40), 30)
        store.add(CUSTOMER, FACT, utcnow(), 30)
        assert [f.text for f in store.facts(CUSTOMER, utcnow())] == [FACT]  # the TTL hides it at once
        assert facts.purge(s, "local") == 1
    assert [r.text for r in _rows(app)] == [FACT]


def test_an_allowed_email_is_stored_sealed_and_returned_to_its_customer(db_url):
    """ADR-0043: with allowedPii the customer's own e-mail is kept; the database holds only ciphertext; access returns it."""
    from tests.runtime.test_longterm import EMAIL_FACT

    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    call = ToolCall("m1", longterm.TOOL, {"fact": EMAIL_FACT})
    state: dict[str, Any] = {
        "provider": ScriptedProvider(
            [Completion("", "fake-chat", 9, 3, tool_calls=(call,)), Completion("Posso guardar?", "fake-chat", 9, 3)]
        )
    }
    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: state["provider"]
    client = TestClient(app, client=LOOPBACK)
    project = client.post("/api/v1/projects", json={"name": "memory-pii"}).json()
    doc = stack(allowedPii=["email"]).model_dump(mode="json", exclude_none=True)
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "memory-pii", "document": doc}).json()["id"]
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "memory"}).status_code in (200, 201)
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    first = client.post(
        f"/runtime/v1/apps/{sid}/invoke", json={"question": "guarda meu e-mail", "sessionValues": {"customer_id": CUSTOMER}}
    ).json()
    state["provider"] = ScriptedProvider([Completion("Guardado.", "fake-chat", 9, 3)])
    client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "sim", "sessionId": first["sessionId"]})
    (row,) = _rows(app)
    assert row.text is None and row.ciphertext and b"example.com" not in row.ciphertext and b"example.com" not in (row.wrapped_key or b"")
    assert [f["text"] for f in client.get(f"/runtime/v1/apps/{sid}/customers/{CUSTOMER}/facts").json()["items"]] == [EMAIL_FACT]
    app.state.db.engine.dispose()
