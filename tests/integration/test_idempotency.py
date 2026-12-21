"""`Idempotency-Key` on the control plane (ADR-0059): a repeated POST returns the first result and does nothing new."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from iakare_api import idempotency
from iakare_api.config import Settings
from iakare_api.idempotency import IdempotentRoute, Reservation, reserve, supports
from iakare_api.main import create_app
from iakare_api.models import AuditEvent, IdempotencyKey, Project, utcnow
from iakare_api.runtime.worker import Worker
from tests.integration.test_auth_api import _routes

KEY = {"Idempotency-Key": "same-request"}
SUPPORTED = {
    "/api/v1/projects",
    "/api/v1/stacks",
    "/api/v1/stacks/import",
    "/api/v1/stacks/{stack_id}/revisions",
    "/api/v1/stacks/{stack_id}/eval/datasets",
    "/api/v1/stacks/{stack_id}/eval/runs",
    "/api/v1/stacks/{stack_id}/plans",
    "/api/v1/stacks/{stack_id}/plans/{plan_id}/approve",
    "/api/v1/stacks/{stack_id}/plans/{plan_id}/apply",
    "/api/v1/stacks/{stack_id}/operations/{operation_id}/verify",
    "/api/v1/stacks/{stack_id}/knowledge/documents/{document_id}/retry",
    "/api/v1/stacks/{stack_id}/knowledge/reindex",
    "/api/v1/members",
}


def _count(client, model) -> int:
    with client.app.state.db.tenant("local") as s:
        return int(s.scalar(select(func.count()).select_from(model)) or 0)


def test_every_post_supports_the_key_or_refuses_it(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{(tmp_path / 'r.db').as_posix()}", worker_enabled=False))
    posts = [r for r in _routes(app) if "POST" in (r.methods or set())]
    assert all(isinstance(r, IdempotentRoute) for r in posts)
    assert {r.path for r in posts if supports(r.dependant)} == SUPPORTED
    for route in posts:  # the permission is checked before a stored response can be replayed
        if supports(route.dependant):
            calls = [d.call for d in route.dependant.dependencies]
            permission = next(i for i, c in enumerate(calls) if getattr(c, "permission", None))
            assert permission < calls.index(idempotency.idempotent), route.path


def test_a_repeat_returns_the_first_response_and_creates_nothing(client):
    first = client.post("/api/v1/projects", json={"name": "once"}, headers=KEY)
    assert first.status_code == 201 and "idempotency-replayed" not in first.headers
    events = _count(client, AuditEvent)
    again = client.post("/api/v1/projects", json={"name": "once"}, headers=KEY)
    assert again.status_code == 201 and again.json() == first.json()
    assert again.headers["idempotency-replayed"] == "true"
    quoted = client.post("/api/v1/projects", json={"name": "once"}, headers={"Idempotency-Key": f'"{KEY["Idempotency-Key"]}"'})
    assert quoted.json() == first.json()  # the IETF draft's quoted form is the same key
    assert _count(client, Project) == 1 and _count(client, AuditEvent) == events
    assert client.post("/api/v1/projects", json={"name": "once"}).status_code == 409  # without the key: as before


def test_the_etag_is_replayed_and_an_unchanged_request_without_a_key_still_creates(client, project):
    body = {"projectId": project["id"], "name": "s"}
    first = client.post("/api/v1/stacks", json=body, headers=KEY)
    again = client.post("/api/v1/stacks", json=body, headers=KEY)
    assert first.status_code == again.status_code == 201
    assert again.json()["id"] == first.json()["id"] and again.headers["etag"] == first.headers["etag"]
    assert client.post("/api/v1/stacks", json=body).json()["id"] != first.json()["id"]


def test_the_same_key_for_another_request_is_refused(client):
    assert client.post("/api/v1/projects", json={"name": "a"}, headers=KEY).status_code == 201
    other = client.post("/api/v1/projects", json={"name": "b"}, headers=KEY)
    assert other.status_code == 422 and other.json()["title"] == "Idempotency key reused"
    assert _count(client, Project) == 1


def test_a_refused_request_frees_the_key(client):
    assert client.post("/api/v1/projects", json={"name": ""}, headers=KEY).status_code == 422  # validation
    client.post("/api/v1/projects", json={"name": "taken"})
    assert client.post("/api/v1/projects", json={"name": "taken"}, headers=KEY).status_code == 409  # a conflict
    assert client.post("/api/v1/projects", json={"name": "free"}, headers=KEY).status_code == 201


def test_a_failure_without_a_known_result_is_never_run_again(client, monkeypatch):
    calls = []

    def broken(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("the process lost the database")

    monkeypatch.setattr("iakare_api.routers.projects.audit", broken)
    with pytest.raises(RuntimeError):
        client.post("/api/v1/projects", json={"name": "x"}, headers=KEY)
    monkeypatch.undo()
    again = client.post("/api/v1/projects", json={"name": "x"}, headers=KEY)
    assert again.status_code == 409 and again.json()["title"] == "Request not finished"
    assert len(calls) == 1 and _count(client, Project) == 0


def test_simultaneous_requests_with_one_key_run_once(client):
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: client.post("/api/v1/projects", json={"name": "race"}, headers=KEY), range(8)))
    created = [a for a in answers if a.status_code == 201]
    assert created and len({a.json()["id"] for a in created}) == 1
    assert sum("idempotency-replayed" not in a.headers for a in created) == 1
    assert all(a.json()["title"] == "Request not finished" for a in answers if a.status_code != 201)
    assert _count(client, Project) == 1


def test_endpoints_without_support_and_invalid_keys_are_refused(client, project):
    stack = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "s"}).json()
    for path in (f"/runtime/v1/apps/{stack['id']}/invoke", f"/api/v1/stacks/{stack['id']}/app-keys"):
        r = client.post(path, json={}, headers=KEY)
        assert r.status_code == 400 and r.json()["title"] == "Idempotency-Key not supported"
    for bad in ("", "x" * 201, "with space"):
        assert client.post("/api/v1/projects", json={"name": "n"}, headers={"Idempotency-Key": bad}).status_code == 400
    chunked = client.post("/api/v1/projects", content=iter([b'{"name":"n"}']), headers=KEY | {"Content-Type": "application/json"})
    assert chunked.status_code == 411
    assert _count(client, IdempotencyKey) == 0


def test_keys_are_separate_per_caller_and_tenant_and_stored_hashed(client):
    db = client.app.state.db
    one = Reservation("local", "ana", "h" * 64)
    reserve(db, one, "f")
    reserve(db, Reservation("local", "bruno", "h" * 64), "g")  # another caller's same key is another key
    reserve(db, Reservation("other", "ana", "h" * 64), "g")
    client.post("/api/v1/projects", json={"name": "p"}, headers=KEY)
    with db.tenant("local") as s:
        rows = s.scalars(select(IdempotencyKey)).all()
        assert all(KEY["Idempotency-Key"] not in (r.key_hash, r.fingerprint) for r in rows)


def test_an_expired_key_can_be_used_again_and_the_worker_deletes_it(client, project):
    db, old = client.app.state.db, utcnow() - timedelta(hours=25)
    key = Reservation("local", "ana", "a" * 64)
    reserve(db, key, "first", now=old)
    reserve(db, key, "second")  # expired: taken over, though the worker has not deleted it yet
    reserve(db, Reservation("local", "ana", "b" * 64), "x", now=old)
    worker = Worker(db, client.app.state.runtime, client.app.state.registry)
    assert worker.purge_sessions()["idempotencyKeys"] == 1
    with db.tenant("local") as s:
        assert [r.fingerprint for r in s.scalars(select(IdempotencyKey))] == ["second"]


def test_the_cli_sends_a_request_again_after_a_lost_answer_and_it_runs_once(client):
    """The CLI's retry (ADR-0059): the first answer is lost on the way back, the second attempt gets it replayed."""
    from iakare_core.eval_cli import Api, Unanswered

    sent: list[dict[str, str]] = []

    def transport(method: str, url: str, body: bytes | None, ctype: str | None, extra: dict[str, str]) -> tuple[int, bytes]:
        sent.append(extra)
        r = client.request(method, url, content=body, headers={"Content-Type": ctype or ""} | extra)
        if len(sent) == 1:
            raise Unanswered("the connection broke before the answer")
        return r.status_code, r.content

    waits: list[float] = []
    project = Api("http://testserver", transport, sleep=waits.append).call("POST", "/api/v1/projects", {"name": "lost"}, idempotent=True)
    assert project["name"] == "lost" and len(waits) == 1
    assert len(sent) == 2 and sent[0] == sent[1] and len(sent[0]["Idempotency-Key"]) == 32
    assert _count(client, Project) == 1
