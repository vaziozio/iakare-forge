"""Studio sign-in in the browser (ADR-0054): the API as the Backend-for-Frontend of RFC 10017 §6.1.

The identity provider is the test issuer (tests/oidc_issuer.py) plus a token endpoint answered in memory. Everything
else is the real path: the login state cookie, PKCE, the code exchange, ID token checks, the session cookie, CSRF
header, roles from memberships, sign-out and the audit log. PostgreSQL only, like every oidc-mode test.
"""

from __future__ import annotations

import base64
import hashlib
import os
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from iakare_api import browser_login, dbadmin
from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.models import AuditEvent, BrowserSession
from tests.oidc_issuer import AUDIENCE, ISSUER, TestIssuer

pytestmark = pytest.mark.skipif(not os.environ.get("IAKARE_TEST_DATABASE_URL"), reason="oidc mode needs PostgreSQL")

CLIENT_ID = "iakare-studio"
SECRET = "studio-client-secret"
STUDIO = {"X-Iakare-Client": "studio"}


class Provider:
    """The identity provider's side: remembers the authorization request, answers the token endpoint."""

    def __init__(self, issuer: TestIssuer) -> None:
        self.issuer = issuer
        self.authorized: dict[str, str] = {}
        self.sub = "ana"
        self.id_claims: dict[str, Any] = {}
        self.exchanges: list[dict[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.exchanges.append(form)
        if request.headers.get("authorization") != "Basic " + base64.b64encode(f"{CLIENT_ID}:{SECRET}".encode()).decode():
            return httpx.Response(401, json={"error": "invalid_client"})
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if form.get("code") != "the-code" or challenge != self.authorized.get("code_challenge"):
            return httpx.Response(400, json={"error": "invalid_grant"})
        claims = {"aud": CLIENT_ID, "nonce": self.authorized["nonce"], "name": "Ana Souza", "email": "ana@client.test"}
        token = self.issuer.token(self.sub, **(claims | self.id_claims))
        return httpx.Response(200, json={"access_token": "opaque", "token_type": "Bearer", "id_token": token})


@pytest.fixture
def studio(db_url) -> Any:
    issuer = TestIssuer()
    verifier = issuer.verifier()
    verifier.authorization_endpoint = f"{ISSUER}/protocol/openid-connect/auth"
    verifier.token_endpoint = f"{ISSUER}/protocol/openid-connect/token"
    verifier.end_session_endpoint = f"{ISSUER}/protocol/openid-connect/logout"
    settings = Settings(
        database_url=db_url,
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_client_id=CLIENT_ID,
        oidc_client_secret=SECRET,
        public_url="https://testserver",
        secrets_master_key=Fernet.generate_key().decode(),
        worker_enabled=False,
    )
    app = create_app(settings, verifier=verifier)
    provider = Provider(issuer)
    app.state.oidc_transport = httpx.MockTransport(provider.handler)
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    dbadmin.grant(settings, ISSUER, "ana", "admin")
    yield {"client": client, "provider": provider, "settings": settings, "app": app, "issuer": issuer}
    app.state.db.engine.dispose()


def sign_in(env: dict[str, Any], next_path: str = "/#stack=s1", code: str = "the-code") -> httpx.Response:
    client, provider = env["client"], env["provider"]
    start = client.get("/auth/login", params={"next": next_path})
    assert start.status_code == 302, start.text
    provider.authorized = {k: v[0] for k, v in parse_qs(urlsplit(start.headers["location"]).query).items()}
    return client.get("/auth/callback", params={"code": code, "state": provider.authorized["state"]})


def replace_cookie(client: TestClient, name: str, value: str) -> None:
    client.cookies.clear()
    client.cookies.set(name, value, domain="testserver")


def cookie_flags(response: httpx.Response, name: str) -> str:
    return next(h for h in response.headers.get_list("set-cookie") if h.startswith(name + "="))


def test_sign_in_runs_the_code_flow_with_pkce_and_gives_only_a_session_cookie(studio):
    client, provider = studio["client"], studio["provider"]
    start = client.get("/auth/login", params={"next": "/#stack=s1"})
    assert start.status_code == 302
    url = urlsplit(start.headers["location"])
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "issuer.test" and url.path.endswith("/auth")
    assert params["response_type"] == "code" and params["client_id"] == CLIENT_ID
    assert params["redirect_uri"] == "https://testserver/auth/callback"
    assert params["code_challenge_method"] == "S256" and len(params["state"]) >= 32 and len(params["nonce"]) >= 32
    login = cookie_flags(start, browser_login.LOGIN_COOKIE).lower()
    assert all(f in login for f in ("secure", "httponly", "samesite=lax", "path=/")) and "domain" not in login

    provider.authorized = params
    done = client.get("/auth/callback", params={"code": "the-code", "state": params["state"]})
    assert done.status_code == 302 and done.headers["location"] == "/#stack=s1"
    session = cookie_flags(done, browser_login.SESSION_COOKIE).lower()
    assert all(f in session for f in ("secure", "httponly", "samesite=strict", "path=/")) and "domain" not in session
    assert "opaque" not in str(done.headers) and "id_token" not in str(done.headers)  # no provider token reaches the browser
    exchange = provider.exchanges[0]
    assert exchange["grant_type"] == "authorization_code" and exchange["redirect_uri"] == "https://testserver/auth/callback"

    me = client.get("/auth/me", headers=STUDIO).json()
    assert me["signedIn"] and me["via"] == "session" and me["user"]["email"] == "ana@client.test"
    assert me["roles"] == [{"projectId": None, "role": "admin"}] and me["tenant"] == "local"
    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 200
    with studio["app"].state.db.auth() as s:
        stored = s.scalars(select(BrowserSession)).all()
    assert len(stored) == 1 and stored[0].token_hash == hashlib.sha256(client.cookies[browser_login.SESSION_COOKIE].encode()).hexdigest()


def test_a_session_request_without_the_studio_header_is_refused(studio):
    client = studio["client"]
    assert sign_in(studio).status_code == 302
    assert client.get("/api/v1/projects").status_code == 403  # CSRF: a cross-site form cannot add the header
    assert client.post("/api/v1/projects", json={"name": "x"}).status_code == 403
    assert client.post("/api/v1/projects", json={"name": "x"}, headers=STUDIO).status_code in (200, 201)


@pytest.mark.parametrize(
    "tamper",
    ["state", "nonce", "audience", "issuer", "code", "cookie", "provider-error"],
)
def test_a_callback_that_does_not_match_its_login_starts_no_session(studio, tamper):
    client, provider = studio["client"], studio["provider"]
    start = client.get("/auth/login")
    provider.authorized = {k: v[0] for k, v in parse_qs(urlsplit(start.headers["location"]).query).items()}
    params = {"code": "the-code", "state": provider.authorized["state"]}
    if tamper == "state":
        params["state"] = "another-state"
    elif tamper == "nonce":
        provider.id_claims = {"nonce": "another-nonce"}
    elif tamper == "audience":
        provider.id_claims = {"aud": "another-client"}
    elif tamper == "issuer":
        provider.id_claims = {"iss": "https://evil.test"}
    elif tamper == "code":
        params["code"] = "stolen-code"
    elif tamper == "cookie":
        replace_cookie(client, browser_login.LOGIN_COOKIE, Fernet(Fernet.generate_key()).encrypt(b"{}").decode())
    elif tamper == "provider-error":
        params = {"error": "access_denied", "state": params["state"]}
    done = client.get("/auth/callback", params=params)
    assert done.status_code == 302 and done.headers["location"] == "/#signin=failed"
    assert browser_login.SESSION_COOKIE not in client.cookies
    assert client.get("/auth/me", headers=STUDIO).json()["signedIn"] is False


@pytest.mark.parametrize("target", ["//evil.test/x", "https://evil.test/", "/\\evil.test", "javascript:alert(1)"])
def test_sign_in_returns_only_to_this_site(studio, target):
    done = sign_in(studio, next_path=target)
    assert done.status_code == 302 and done.headers["location"] == "/"


def test_sign_out_ends_the_session_here_and_points_to_the_provider(studio):
    client = studio["client"]
    sign_in(studio)
    token = client.cookies[browser_login.SESSION_COOKIE]
    assert client.post("/auth/logout").status_code == 403  # the studio header is needed here too
    out = client.post("/auth/logout", headers=STUDIO)
    assert out.status_code == 200
    redirect = urlsplit(out.json()["redirect"])
    assert redirect.path.endswith("/logout") and parse_qs(redirect.query)["post_logout_redirect_uri"] == ["https://testserver/"]
    replace_cookie(client, browser_login.SESSION_COOKIE, token)  # a copied cookie is dead after sign-out
    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 401
    with studio["app"].state.db.tenant("local") as s:
        actions = [e.action for e in s.scalars(select(AuditEvent).where(AuditEvent.action.like("auth.%")).order_by(AuditEvent.created_at))]
    assert actions == ["auth.sign_in", "auth.sign_out"]


def test_an_idle_or_expired_session_ends(studio):
    client, settings = studio["client"], studio["settings"]
    sign_in(studio)
    with studio["app"].state.db.auth() as s:
        row = s.scalars(select(BrowserSession)).one()
        row.last_seen_at = row.last_seen_at - timedelta(minutes=settings.browser_session_idle_minutes + 1)
        s.commit()
    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 401
    assert client.get("/auth/me", headers=STUDIO).json() == {"mode": "oidc", "signIn": True, "signedIn": False, "sessionEnded": True}


def test_roles_come_from_memberships_at_every_request(studio):
    client, settings = studio["client"], studio["settings"]
    sign_in(studio)
    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 200
    dbadmin.revoke(settings, ISSUER, "ana")
    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 403
    assert client.get("/auth/me", headers=STUDIO).json()["roles"] == []


def test_a_new_sign_in_replaces_the_old_session(studio):
    client = studio["client"]
    sign_in(studio)
    first = client.cookies[browser_login.SESSION_COOKIE]
    sign_in(studio)
    assert client.cookies[browser_login.SESSION_COOKIE] != first
    replace_cookie(client, browser_login.SESSION_COOKIE, first)
    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 401


def test_without_a_client_id_there_is_no_browser_sign_in(db_url):
    settings = Settings(database_url=db_url, auth_mode="oidc", oidc_issuer=ISSUER, oidc_audience=AUDIENCE, worker_enabled=False)
    app = create_app(settings, verifier=TestIssuer().verifier())
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    assert client.get("/auth/login").status_code == 404
    assert client.get("/auth/me").json() == {"mode": "oidc", "signIn": False, "signedIn": False}
    app.state.db.engine.dispose()


def test_a_person_in_two_tenants_switches_between_them(studio):
    """ADR-0056: the session is the person's; each request names its tenant, checked against their roles."""
    client = studio["client"]
    dbadmin.grant(studio["settings"], ISSUER, "ana", "viewer", tenant="acme")
    assert sign_in(studio).status_code == 302
    first = client.get("/auth/me", headers=STUDIO).json()
    assert first["tenants"] == ["acme", "local"] and first["tenant"] == "acme"
    assert first["tenantNames"] == {"acme": "acme", "local": "local"}
    assert first["roles"] == [{"projectId": None, "role": "viewer"}]
    local = client.get("/auth/me", headers=STUDIO | {"X-Iakare-Tenant": "local"}).json()
    assert local["tenant"] == "local" and local["roles"] == [{"projectId": None, "role": "admin"}]

    assert client.get("/api/v1/projects", headers=STUDIO).status_code == 400  # which tenant must be said
    in_local = STUDIO | {"X-Iakare-Tenant": "local"}
    in_acme = STUDIO | {"X-Iakare-Tenant": "acme"}
    made = client.post("/api/v1/projects", json={"name": "only-in-local"}, headers=in_local)
    assert made.status_code in (200, 201)
    assert "only-in-local" not in [p["name"] for p in client.get("/api/v1/projects", headers=in_acme).json()]
    assert client.post("/api/v1/projects", json={"name": "x"}, headers=in_acme).status_code == 403  # a viewer there
    elsewhere = client.get("/api/v1/projects", headers=STUDIO | {"X-Iakare-Tenant": "globex"})
    assert elsewhere.status_code == 403
    assert client.get("/auth/me", headers=STUDIO | {"X-Iakare-Tenant": "globex"}).json()["tenant"] == "acme"
