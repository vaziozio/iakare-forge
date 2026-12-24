"""Authentication and roles through the API (ADR-0032, phase A2).

Everywhere: every route declares the permission listed here; local mode refuses other machines; `oidc` mode refuses
SQLite; the CLI grant; the second-approver option.

On PostgreSQL only (`oidc` mode needs it): tokens through the API, then sweeps of every route for each role. A sweep
only checks refusals, which happen before the route runs, so it has no side effects.
"""

from __future__ import annotations

import os
import re
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from iakare_api import dbadmin
from iakare_api.auth import PERMISSIONS
from iakare_api.config import Settings
from iakare_api.db import make_engine
from iakare_api.main import create_app
from iakare_api.models import AuditEvent
from tests.integration.loopback import LOOPBACK
from tests.integration.test_deploy_api import plan
from tests.integration.test_online_eval import online  # noqa: F401 - the fixture is used by name
from tests.integration.test_tenancy import app_role_url  # noqa: F401 - the fixture is used by name
from tests.oidc_issuer import AUDIENCE, ISSUER, TestIssuer

pg_only = pytest.mark.skipif(not os.environ.get("IAKARE_TEST_DATABASE_URL"), reason="oidc mode needs PostgreSQL")

# Every route and its permission. A new route must be added here on purpose (and so get a permission).
EXPECTED: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/budgets"): "tenant:read",  # ADR-0045: the scope's own role is checked in the route
    ("PUT", "/api/v1/budgets"): "tenant:read",
    ("GET", "/api/v1/budgets/for-design/{stack_id}"): "tenant:read",
    ("DELETE", "/api/v1/budgets/{budget_id}"): "tenant:read",
    ("GET", "/api/v1/budgets/{budget_id}/drivers"): "tenant:read",
    ("GET", "/api/v1/registry"): "tenant:read",
    ("GET", "/api/v1/registry/components"): "tenant:read",
    ("GET", "/api/v1/registry/components/{component_id}/{version}"): "tenant:read",
    ("GET", "/api/v1/registry/templates"): "tenant:read",
    ("POST", "/api/v1/registry/templates/{template_id}/{version}/instantiate"): "tenant:read",
    ("POST", "/api/v1/projects"): "project:create",
    ("GET", "/api/v1/projects"): "tenant:read",
    ("GET", "/api/v1/projects/{project_id}/stacks"): "stack:read",
    ("PATCH", "/api/v1/projects/{project_id}"): "project:manage",
    ("GET", "/api/v1/projects/{project_id}/release-policy"): "stack:read",
    ("GET", "/runtime/v1/apps"): "tenant:read",
    ("GET", "/api/v1/projects/{project_id}/quality"): "stack:read",
    ("PATCH", "/api/v1/stacks/{stack_id}/eval/datasets/{dataset_id}"): "project:manage",
    ("PUT", "/api/v1/projects/{project_id}/release-policy"): "project:manage",
    ("DELETE", "/api/v1/projects/{project_id}/release-policy"): "project:manage",
    ("GET", "/api/v1/projects/{project_id}/eval-transcripts"): "stack:read",
    ("PUT", "/api/v1/projects/{project_id}/eval-transcripts"): "project:manage",
    ("DELETE", "/api/v1/projects/{project_id}/eval-transcripts"): "project:manage",
    ("GET", "/api/v1/stacks/{stack_id}/eval/runs/{run_id}/transcripts"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/eval/runs/{run_id}/feedback"): "stack:read",
    ("PUT", "/api/v1/stacks/{stack_id}/eval/runs/{run_id}/feedback"): "stack:edit",
    ("POST", "/api/v1/stacks/{stack_id}/app-keys"): "deploy",
    ("GET", "/api/v1/stacks/{stack_id}/app-keys"): "deploy",
    ("DELETE", "/api/v1/stacks/{stack_id}/app-keys/{key_id}"): "deploy",
    ("POST", "/api/v1/stacks"): "tenant:design",
    ("POST", "/api/v1/stacks/import"): "tenant:design",
    ("GET", "/api/v1/stacks/{stack_id}"): "stack:read",
    ("PUT", "/api/v1/stacks/{stack_id}/draft"): "stack:edit",
    ("POST", "/api/v1/stacks/{stack_id}/revisions"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/revisions"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/revisions/{revision}"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/export"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/diff"): "stack:read",
    ("POST", "/api/v1/validations"): "tenant:design",
    ("GET", "/api/v1/validations/{validation_id}"): "tenant:read",
    ("POST", "/api/v1/wizard/recommendations"): "tenant:design",
    ("POST", "/api/v1/wizard/files"): "tenant:design",
    ("POST", "/api/v1/wizard/chunking"): "tenant:design",
    ("POST", "/api/v1/wizard/interpret"): "tenant:design",
    ("GET", "/api/v1/secrets"): "tenant:design",
    ("PUT", "/api/v1/secrets"): "secrets:manage",
    ("DELETE", "/api/v1/secrets"): "secrets:manage",
    ("GET", "/api/v1/members"): "members:manage",
    ("POST", "/api/v1/members"): "members:manage",
    ("DELETE", "/api/v1/members/{membership_id}"): "members:manage",
    ("POST", "/api/v1/connections/models"): "tenant:design",
    ("POST", "/api/v1/connections/tools"): "tenant:design",
    ("GET", "/api/v1/local-models"): "tenant:read",
    ("GET", "/api/v1/stacks/{stack_id}/runtime/status"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/knowledge"): "stack:read",
    ("POST", "/api/v1/stacks/{stack_id}/knowledge/documents"): "stack:edit",
    ("PATCH", "/api/v1/stacks/{stack_id}/knowledge/documents/{document_id}"): "stack:edit",
    ("DELETE", "/api/v1/stacks/{stack_id}/knowledge/documents/{document_id}"): "stack:edit",
    ("POST", "/api/v1/stacks/{stack_id}/knowledge/documents/{document_id}/retry"): "stack:edit",
    ("POST", "/api/v1/stacks/{stack_id}/knowledge/reindex"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/runs/{run_id}"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/dashboard"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/runs"): "stack:read",
    ("POST", "/runtime/v1/apps/{stack_id}/invoke"): "stack:run",
    ("PUT", "/runtime/v1/apps/{stack_id}/runs/{run_id}/feedback"): "stack:run",
    ("DELETE", "/runtime/v1/apps/{stack_id}/sessions/{session_id}"): "stack:run",
    ("GET", "/runtime/v1/apps/{stack_id}/customers/{customer_id}/facts"): "stack:run",
    ("DELETE", "/runtime/v1/apps/{stack_id}/customers/{customer_id}/facts"): "stack:run",
    ("DELETE", "/runtime/v1/apps/{stack_id}/customers/{customer_id}/facts/{fact_id}"): "stack:run",
    ("POST", "/runtime/v1/apps/{stack_id}/invoke/stream"): "stack:run",
    ("POST", "/api/v1/stacks/{stack_id}/eval/datasets"): "stack:edit",
    ("POST", "/api/v1/stacks/{stack_id}/eval/datasets/preview"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/eval/golden-set/suggestion"): "stack:edit",
    ("POST", "/api/v1/stacks/{stack_id}/eval/golden-set"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/eval/datasets"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/eval/datasets/{dataset_id}"): "stack:read",
    ("POST", "/api/v1/stacks/{stack_id}/eval/runs"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/eval/runs"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/eval/runs/{run_id}"): "stack:read",
    ("POST", "/api/v1/stacks/{stack_id}/eval/runs/{run_id}/cancel"): "stack:edit",
    ("GET", "/api/v1/stacks/{stack_id}/eval/runs/{run_id}/gate"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/eval/online"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/release"): "stack:read",
    ("POST", "/api/v1/stacks/{stack_id}/plans"): "deploy",
    ("GET", "/api/v1/stacks/{stack_id}/plans"): "stack:read",
    ("GET", "/api/v1/stacks/{stack_id}/plans/{plan_id}"): "stack:read",
    ("POST", "/api/v1/stacks/{stack_id}/plans/{plan_id}/approve"): "deploy",
    ("POST", "/api/v1/stacks/{stack_id}/plans/{plan_id}/apply"): "deploy",
    ("GET", "/api/v1/stacks/{stack_id}/operations/{operation_id}"): "stack:read",
    ("POST", "/api/v1/stacks/{stack_id}/operations/{operation_id}/verify"): "deploy",
    ("GET", "/api/v1/review/queue"): "tenant:read",
    ("GET", "/api/v1/review/golden-sets/{dataset_id}"): "stack:read",
    ("GET", "/api/v1/review/golden-sets/{dataset_id}/sources"): "stack:edit",
}
OPEN = {"/health/live", "/health/ready"}  # no data: Compose and load balancers probe them
# Studio sign-in (ADR-0054): how a person gets a session; each route checks its own login state or session cookie.
OPEN |= {"/auth/login", "/auth/callback", "/auth/logout", "/auth/me"}


def _routes(app: Any) -> list[APIRoute]:
    out: list[APIRoute] = []
    for r in app.routes:
        inner = getattr(r, "original_router", None)  # FastAPI keeps included routers as their own route objects
        for route in inner.routes if inner is not None else [r]:
            if isinstance(route, APIRoute):
                out.append(route)
    return out


def _permissions(route: APIRoute) -> list[str]:
    return [p for d in route.dependant.dependencies if (p := getattr(d.call, "permission", None))]


def test_every_route_declares_the_permission_listed_here(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{(tmp_path / 'r.db').as_posix()}", worker_enabled=False))
    found: dict[tuple[str, str], str] = {}
    for route in _routes(app):
        if route.path in OPEN:
            assert _permissions(route) == [], route.path
            continue
        declared = _permissions(route)
        assert len(declared) == 1, f"{route.path} declares {declared}"
        for method in route.methods - {"HEAD"}:
            found[(method, route.path)] = declared[0]
    assert found == EXPECTED
    assert set(found.values()) <= set(PERMISSIONS)


def test_local_mode_refuses_other_machines(db_url):
    app = create_app(Settings(database_url=db_url, worker_enabled=False, local_trusted_proxies="172.30.0.0/16"))
    remote = TestClient(app)  # Starlette reports the client as "testclient", which is not an address
    r = remote.get("/api/v1/projects")
    assert r.status_code == 403 and r.json()["title"] == "Local mode"
    assert remote.get("/health/live").status_code == 200
    assert TestClient(app, client=("10.1.2.3", 5000)).get("/api/v1/projects").status_code == 403
    assert TestClient(app, client=LOOPBACK).get("/api/v1/projects").status_code == 200
    assert TestClient(app, client=("172.30.0.7", 5000)).get("/api/v1/projects").status_code == 200  # the web container
    app.state.db.engine.dispose()


def test_oidc_mode_needs_postgresql_and_an_issuer(tmp_path):
    sqlite = f"sqlite:///{(tmp_path / 'o.db').as_posix()}"
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        create_app(Settings(database_url=sqlite, auth_mode="oidc", oidc_issuer=ISSUER, oidc_audience=AUDIENCE))
    with pytest.raises(RuntimeError, match="IAKARE_OIDC_ISSUER"):
        create_app(Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:1/x", auth_mode="oidc"))


def test_the_cli_grants_and_revokes_roles(db_url):
    settings = Settings(database_url=db_url)
    client = TestClient(create_app(Settings(database_url=db_url, worker_enabled=False)), client=LOOPBACK)
    pid = client.post("/api/v1/projects", json={"name": "granted"}).json()["id"]
    assert dbadmin.grant(settings, ISSUER, "alice", "editor", pid).startswith("granted")
    assert dbadmin.grant(settings, ISSUER, "alice", "editor", pid).startswith("unchanged")
    assert dbadmin.grant(settings, ISSUER, "alice", "viewer").startswith("granted")
    with pytest.raises(ValueError, match="not found"):
        dbadmin.grant(settings, ISSUER, "alice", "editor", "no-such-project")
    with pytest.raises(ValueError, match="role must be"):
        dbadmin.grant(settings, ISSUER, "alice", "owner")
    rows = dbadmin.members(settings)
    assert sorted((m["subject"], m["role"], m["project"]) for m in rows) == [("alice", "editor", pid), ("alice", "viewer", None)]
    assert dbadmin.revoke(settings, ISSUER, "alice", project=pid) == 1
    assert dbadmin.revoke(settings, ISSUER, "nobody") == 0
    with client.app.state.db.tenant("local") as s:  # type: ignore[attr-defined]
        audits = s.scalars(select(AuditEvent).where(AuditEvent.action.like("membership.%"))).all()
        assert [(a.action, a.actor, a.via) for a in audits] == [
            ("membership.grant", "dbadmin", "cli"),
            ("membership.grant", "dbadmin", "cli"),
            ("membership.revoke", "dbadmin", "cli"),
        ]
    client.app.state.db.engine.dispose()  # type: ignore[attr-defined]


def test_a_second_approver_can_be_required(online):  # noqa: F811
    client, _, sid, _, _ = online(require_second_approver=True)
    p = plan(client, sid)
    r = client.post(f"/api/v1/stacks/{sid}/plans/{p['id']}/approve", json={"hash": p["hash"]})
    assert r.status_code == 403 and r.json()["title"] == "Second approver required"


# --- oidc mode, PostgreSQL ------------------------------------------------------------------------------------------

ZERO = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def oidc(db_url) -> Any:
    issuer = TestIssuer()
    settings = Settings(database_url=db_url, auth_mode="oidc", oidc_issuer=ISSUER, oidc_audience=AUDIENCE, worker_enabled=False)
    app = create_app(settings, verifier=issuer.verifier())
    client = TestClient(app)
    dbadmin.grant(settings, ISSUER, "admin", "admin")
    as_admin = issuer.bearer("admin", email="admin@x.test", name="Admin")
    projects = {name: client.post("/api/v1/projects", json={"name": name}, headers=as_admin).json()["id"] for name in ("p", "q")}
    stacks = {
        name: client.post("/api/v1/stacks", json={"projectId": pid, "name": f"s-{name}"}, headers=as_admin).json()["id"]
        for name, pid in projects.items()
    }
    cases = [{"id": "c1", "turns": [{"user": "q?", "expect": {"answerContains": ["a"]}}]}]
    r = client.post(f"/api/v1/stacks/{stacks['p']}/eval/datasets", params={"name": "d", "format": "json"}, json=cases, headers=as_admin)
    assert r.status_code in (200, 201), r.text
    for sub, role, project in [
        ("viewer", "viewer", "p"),
        ("editor", "editor", "p"),
        ("operator", "operator", "p"),
        ("outsider", "editor", "q"),
    ]:
        dbadmin.grant(settings, ISSUER, sub, role, projects[project])
    yield {"client": client, "issuer": issuer, "settings": settings, "projects": projects, "stacks": stacks, "dataset": r.json()["id"]}
    app.state.db.engine.dispose()


def _url(path: str, ids: dict[str, str]) -> str:
    """Project p's resources for its ids; any other path parameter gets a value that names nothing."""
    ids = ids | {"revision": "1", "version": "0.1.0"}
    return re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), ZERO), path)


def _sweep(env: dict[str, Any], sub: str, permissions: set[str]) -> dict[str, int]:
    """Status of every route with one of these permissions, called by `sub` on project p's resources (no body)."""
    client, issuer = env["client"], env["issuer"]
    ids = {"stack_id": env["stacks"]["p"], "project_id": env["projects"]["p"], "dataset_id": env["dataset"]}
    out = {}
    for (method, path), permission in EXPECTED.items():
        if permission in permissions:
            url = _url(path, ids)
            out[f"{method} {path}"] = client.request(method, url, headers=issuer.bearer(sub)).status_code
    return out


@pg_only
def test_tokens_through_the_api(oidc):
    client, issuer = oidc["client"], oidc["issuer"]
    missing = client.get("/api/v1/projects")
    assert missing.status_code == 401 and missing.headers["WWW-Authenticate"] == 'Bearer realm="iakare"'
    bad = client.get("/api/v1/projects", headers={"Authorization": "Bearer " + issuer.token("admin", aud="other")})
    assert bad.status_code == 401 and "invalid_token" in bad.headers["WWW-Authenticate"]
    assert client.get("/api/v1/projects", headers={"Authorization": "Basic YTpi"}).status_code == 401
    nobody = client.get("/api/v1/projects", headers=issuer.bearer("nobody"))
    assert nobody.status_code == 403 and nobody.json()["title"] == "No access"
    assert client.get("/health/ready").status_code == 200


@pg_only
def test_a_project_you_have_no_role_in_does_not_exist_for_you(oidc):
    swept = _sweep(oidc, "outsider", {"stack:read", "stack:edit", "stack:run", "deploy", "project:manage"})
    assert set(swept.values()) == {404}, {k: v for k, v in swept.items() if v != 404}
    client, issuer = oidc["client"], oidc["issuer"]
    names = [p["name"] for p in client.get("/api/v1/projects", headers=issuer.bearer("outsider")).json()]
    assert names == ["q"]
    hidden = client.get(f"/api/v1/stacks/{oidc['stacks']['p']}", headers=issuer.bearer("outsider")).json()
    missing = client.get(f"/api/v1/stacks/{ZERO}", headers=issuer.bearer("outsider")).json()
    assert (hidden["status"], hidden["title"]) == (missing["status"], missing["title"]) == (404, "Stack not found")


@pg_only
@pytest.mark.parametrize(
    ("sub", "refused"),
    [
        (
            "viewer",
            {"stack:edit", "stack:run", "deploy", "tenant:design", "project:create", "project:manage", "secrets:manage", "members:manage"},
        ),
        ("editor", {"deploy", "project:create", "project:manage", "secrets:manage", "members:manage"}),
        ("operator", {"stack:edit", "stack:run", "tenant:design", "project:create", "project:manage", "secrets:manage", "members:manage"}),
    ],
)
def test_each_role_is_refused_what_it_does_not_grant(oidc, sub, refused):
    swept = _sweep(oidc, sub, refused)
    assert swept and set(swept.values()) == {403}, {k: v for k, v in swept.items() if v != 403}
    allowed = _sweep(oidc, sub, {"stack:read", "tenant:read"} | ({"stack:edit"} if sub == "editor" else set()))
    assert not {k: v for k, v in allowed.items() if v in (401, 403)}, allowed  # reached the route (any other status)


@pg_only
def test_an_editor_edits_and_creates_designs_only_in_its_project(oidc):
    client, issuer, projects = oidc["client"], oidc["issuer"], oidc["projects"]
    as_editor = issuer.bearer("editor")
    created = client.post("/api/v1/stacks", json={"projectId": projects["p"], "name": "mine"}, headers=as_editor)
    assert created.status_code == 201
    other = client.post("/api/v1/stacks", json={"projectId": projects["q"], "name": "theirs"}, headers=as_editor)
    assert (other.status_code, other.json()["title"]) == (404, "Project not found")
    sid = created.json()["id"]
    doc = client.get(f"/api/v1/stacks/{sid}", headers=as_editor)
    put = client.put(
        f"/api/v1/stacks/{sid}/draft", json={"document": doc.json()["draft"]}, headers=as_editor | {"If-Match": doc.headers["ETag"]}
    )
    assert put.status_code == 200, put.text


@pg_only
def test_ask_as_needs_the_editor_role(oidc):
    client, issuer, sid = oidc["client"], oidc["issuer"], oidc["stacks"]["p"]
    url = f"/api/v1/stacks/{sid}/knowledge"  # this design has no knowledge base: the route itself answers 409
    assert client.get(url, headers=issuer.bearer("viewer")).status_code == 409
    asked = client.get(url, headers=issuer.bearer("viewer") | {"X-Iakare-Principal": "ceo"})
    assert asked.status_code == 403 and "editor" in asked.json()["detail"]
    assert client.get(url, headers=issuer.bearer("editor") | {"X-Iakare-Principal": "ceo"}).status_code == 409


@pg_only
def test_a_revoked_membership_ends_access_at_the_next_request(oidc):
    client, issuer, settings = oidc["client"], oidc["issuer"], oidc["settings"]
    url = f"/api/v1/stacks/{oidc['stacks']['p']}"
    assert client.get(url, headers=issuer.bearer("viewer")).status_code == 200
    assert dbadmin.revoke(settings, ISSUER, "viewer", project=oidc["projects"]["p"]) == 1
    assert client.get(url, headers=issuer.bearer("viewer")).status_code == 403  # no role left anywhere


@pg_only
def test_the_audit_names_the_user_and_how_they_signed_in(oidc):
    with oidc["client"].app.state.db.tenant("local") as s:
        events = s.scalars(select(AuditEvent).where(AuditEvent.action == "project.create")).all()
    users = {e.actor for e in events}
    assert len(users) == 1 and "admin" not in users and all(e.via == "token" for e in events)  # the user id, not the subject


@pg_only
def test_a_user_of_several_tenants_names_one(oidc):
    client, issuer, settings = oidc["client"], oidc["issuer"], oidc["settings"]
    dbadmin.grant(settings, ISSUER, "editor", "viewer", tenant="acme")
    assert client.get("/api/v1/projects", headers=issuer.bearer("editor")).json()["title"] == "Tenant required"
    acme = client.get("/api/v1/projects", headers=issuer.bearer("editor") | {"X-Iakare-Tenant": "acme"})
    assert acme.status_code == 200 and acme.json() == []
    local = client.get("/api/v1/projects", headers=issuer.bearer("editor") | {"X-Iakare-Tenant": "local"})
    assert [p["name"] for p in local.json()] == ["p"]
    assert client.get("/api/v1/projects", headers=issuer.bearer("editor") | {"X-Iakare-Tenant": "other"}).status_code == 403


@pg_only
def test_sign_in_works_under_row_level_security_and_memberships_stay_in_their_tenant(app_role_url, db_url):  # noqa: F811
    issuer = TestIssuer()
    owner = Settings(database_url=db_url)
    dbadmin.grant(owner, ISSUER, "alice", "editor")
    dbadmin.grant(owner, ISSUER, "bob", "viewer", tenant="acme")
    settings = Settings(database_url=app_role_url, auth_mode="oidc", oidc_issuer=ISSUER, oidc_audience=AUDIENCE, worker_enabled=False)
    app = create_app(settings, verifier=issuer.verifier())
    client = TestClient(app)
    assert client.post("/api/v1/projects", json={"name": "rls"}, headers=issuer.bearer("alice")).status_code == 201
    assert client.get("/api/v1/projects", headers=issuer.bearer("bob")).json() == []  # acme has no project
    engine = make_engine(app_role_url)
    with engine.connect() as conn:

        def count(tenant: str, scope: str) -> int:
            with conn.begin():
                conn.execute(
                    text("SELECT set_config('iakare.tenant_id', :t, true), set_config('iakare.scope', :s, true)"), {"t": tenant, "s": scope}
                )
                return int(conn.execute(text("SELECT count(*) FROM memberships")).scalar_one())

        assert (count("local", ""), count("acme", ""), count("", ""), count("", "auth")) == (1, 1, 0, 2)
        with pytest.raises(DBAPIError), conn.begin():  # the sign-in scope reads; it cannot grant
            conn.execute(text("SELECT set_config('iakare.scope', 'auth', true)"))
            conn.execute(
                text(
                    "INSERT INTO memberships (id, tenant_id, user_id, project_id, role, created_by, created_at)"
                    " SELECT 'm-x', 'local', id, NULL, 'admin', 'x', CURRENT_TIMESTAMP FROM users LIMIT 1"
                )
            )
    engine.dispose()
    app.state.db.engine.dispose()


@pg_only
def test_only_a_project_admin_may_release_without_passing_evidence(oidc):
    """ADR-0046: an operator may plan and approve releases, but not waive the project's release policy."""
    client, issuer, sid = oidc["client"], oidc["issuer"], oidc["stacks"]["p"]
    body = {"gateOverride": {"reason": "hotfix for an outage"}}
    r = client.post(f"/api/v1/stacks/{sid}/plans", json=body, headers=issuer.bearer("operator"))
    assert (r.status_code, r.json()["title"]) == (403, "Project admin required")
    policy = {"checks": [{"metric": "passRate", "op": ">=", "value": 0.9}]}
    assert (
        client.put(f"/api/v1/projects/{oidc['projects']['p']}/release-policy", json=policy, headers=issuer.bearer("operator")).status_code
        == 403
    )
