"""Members screen API (ADR-0055): list, grant and remove roles as an admin of every project. PostgreSQL only."""

from __future__ import annotations

import os
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from iakare_api import dbadmin
from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.models import AuditEvent, User
from tests.oidc_issuer import AUDIENCE, ISSUER, TestIssuer

pytestmark = pytest.mark.skipif(not os.environ.get("IAKARE_TEST_DATABASE_URL"), reason="oidc mode needs PostgreSQL")


@pytest.fixture
def team(db_url) -> Any:
    issuer = TestIssuer()
    settings = Settings(database_url=db_url, auth_mode="oidc", oidc_issuer=ISSUER, oidc_audience=AUDIENCE, worker_enabled=False)
    app = create_app(settings, verifier=issuer.verifier())
    client = TestClient(app)
    dbadmin.grant(settings, ISSUER, "ana", "admin")
    ana = issuer.bearer("ana", email="ana@client.test", name="Ana")
    project = client.post("/api/v1/projects", json={"name": "p"}, headers=ana).json()["id"]
    yield {"client": client, "issuer": issuer, "settings": settings, "ana": ana, "project": project, "app": app}
    app.state.db.engine.dispose()


def first_visit(env: dict[str, Any], sub: str, **claims: Any) -> dict[str, str]:
    """A person signs in once: they have no role yet, and now an admin can find them."""
    headers = env["issuer"].bearer(sub, **claims)
    assert env["client"].get("/api/v1/projects", headers=headers).status_code == 403
    return headers


def test_an_admin_sees_members_and_people_waiting_for_a_role(team):
    client = team["client"]
    first_visit(team, "bruno", email="bruno@client.test", name="Bruno")
    body = client.get("/api/v1/members", headers=team["ana"]).json()
    assert body["mode"] == "oidc"
    assert [(p["name"], [(r["role"], r["projectId"]) for r in p["roles"]]) for p in body["items"]] == [("Ana", [("admin", None)])]
    assert [p["email"] for p in body["waiting"]] == ["bruno@client.test"]
    assert body["projects"] == [{"id": team["project"], "name": "p"}]


def test_a_role_given_by_email_applies_at_once_and_is_audited(team):
    client = team["client"]
    bruno = first_visit(team, "bruno", email="Bruno@Client.test")
    r = client.post(
        "/api/v1/members", json={"email": "bruno@client.test", "role": "editor", "projectId": team["project"]}, headers=team["ana"]
    )
    assert r.status_code == 201 and r.json()["created"] is True
    assert client.get("/api/v1/projects", headers=bruno).status_code == 200
    again = client.post(
        "/api/v1/members", json={"email": "bruno@client.test", "role": "editor", "projectId": team["project"]}, headers=team["ana"]
    )
    assert again.json()["created"] is False and again.json()["id"] == r.json()["id"]

    assert client.delete(f"/api/v1/members/{r.json()['id']}", headers=team["ana"]).status_code == 204
    assert client.get("/api/v1/projects", headers=bruno).status_code == 403  # ends at the next request
    with team["app"].state.db.auth() as s:
        ana_id = s.scalar(select(User.id).where(User.subject == "ana"))
    with team["app"].state.db.tenant("local") as s:
        events = s.scalars(select(AuditEvent).where(AuditEvent.action.like("membership.%")).order_by(AuditEvent.created_at)).all()
    mine = [(e.action, e.actor, e.detail["role"]) for e in events if e.actor == ana_id]
    assert mine == [("membership.grant", ana_id, "editor"), ("membership.revoke", ana_id, "editor")]


def test_no_role_goes_to_someone_who_never_signed_in_or_whose_email_is_unverified(team):
    client = team["client"]
    unknown = client.post("/api/v1/members", json={"email": "nobody@client.test", "role": "viewer", "projectId": None}, headers=team["ana"])
    assert unknown.status_code == 404
    first_visit(team, "mallory", email="boss@client.test", email_verified=False)
    claimed = client.post("/api/v1/members", json={"email": "boss@client.test", "role": "admin", "projectId": None}, headers=team["ana"])
    assert claimed.status_code == 404  # the provider did not vouch for this email, so it was never stored
    bad = client.post("/api/v1/members", json={"email": "x@y.z", "userId": "u", "role": "viewer", "projectId": None}, headers=team["ana"])
    assert bad.status_code == 422


def test_two_people_with_one_email_are_picked_by_id(team):
    client = team["client"]
    first_visit(team, "carla-1", email="carla@client.test")
    first_visit(team, "carla-2", email="carla@client.test")
    r = client.post("/api/v1/members", json={"email": "carla@client.test", "role": "viewer", "projectId": None}, headers=team["ana"])
    assert r.status_code == 409
    waiting = client.get("/api/v1/members", headers=team["ana"]).json()["waiting"]
    pick = next(p for p in waiting if p["subject"] == "carla-2")
    by_id = client.post("/api/v1/members", json={"userId": pick["userId"], "role": "viewer", "projectId": None}, headers=team["ana"])
    assert by_id.status_code == 201


def test_the_last_admin_of_every_project_stays(team):
    client = team["client"]
    mine = client.get("/api/v1/members", headers=team["ana"]).json()["items"][0]["roles"][0]["id"]
    assert client.delete(f"/api/v1/members/{mine}", headers=team["ana"]).status_code == 409
    first_visit(team, "dora", email="dora@client.test")
    client.post("/api/v1/members", json={"email": "dora@client.test", "role": "admin", "projectId": None}, headers=team["ana"])
    assert client.delete(f"/api/v1/members/{mine}", headers=team["ana"]).status_code == 204
    assert client.get("/api/v1/members", headers=team["ana"]).status_code == 403  # Ana removed her own admin role


def test_a_role_only_goes_to_a_project_of_this_tenant(team):
    client = team["client"]
    first_visit(team, "eva", email="eva@client.test")
    r = client.post(
        "/api/v1/members",
        json={"email": "eva@client.test", "role": "viewer", "projectId": "00000000-0000-0000-0000-000000000000"},
        headers=team["ana"],
    )
    assert r.status_code == 404
    assert client.delete("/api/v1/members/00000000-0000-0000-0000-000000000000", headers=team["ana"]).status_code == 404


def test_a_project_admin_cannot_manage_members(team):
    client = team["client"]
    first_visit(team, "fabio", email="fabio@client.test")
    client.post("/api/v1/members", json={"email": "fabio@client.test", "role": "admin", "projectId": team["project"]}, headers=team["ana"])
    fabio = team["issuer"].bearer("fabio", email="fabio@client.test")
    assert client.get("/api/v1/members", headers=fabio).status_code == 403
    assert (
        client.post("/api/v1/members", json={"email": "fabio@client.test", "role": "admin", "projectId": None}, headers=fabio).status_code
        == 403
    )


def test_local_mode_lists_no_members_and_grants_nothing(make_client):
    client = make_client()
    body = client.get("/api/v1/members").json()
    assert body["mode"] == "local" and body["items"] == [] and body["waiting"] is None
    r = client.post("/api/v1/members", json={"email": "a@b.c", "role": "viewer", "projectId": None})
    assert r.status_code == 409
