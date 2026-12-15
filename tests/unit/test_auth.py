"""Authentication and roles (ADR-0032, phase A2): the role matrix, token verification and the loopback rule."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from iakare_api import auth
from iakare_api.auth import PERMISSIONS, IssuerUnavailable, LocalPolicy, Principal, TokenRejected, discover
from iakare_api.errors import ProblemError
from iakare_core.eval_cli import ApiError, auth_headers
from tests.oidc_issuer import AUDIENCE, ISSUER, TestIssuer

# role -> permissions it grants, in its project (project permissions) or as a tenant-wide role (all of them).
MATRIX = {
    "viewer": {"tenant:read", "stack:read"},
    "editor": {"tenant:read", "tenant:design", "project:create", "stack:read", "stack:edit", "stack:run"},
    "operator": {"tenant:read", "stack:read", "deploy"},
    "admin": set(PERMISSIONS),
}


@pytest.mark.parametrize("role", list(MATRIX))
def test_tenant_wide_roles_grant_exactly_the_matrix(role):
    p = Principal("u", "t", {None: frozenset({role})}, via="token")
    assert {perm for perm in PERMISSIONS if p.can(perm, "any-project")} == MATRIX[role]  # type: ignore[arg-type]


@pytest.mark.parametrize("role", list(MATRIX))
def test_a_project_role_stays_in_its_project(role):
    p = Principal("u", "t", {"p1": frozenset({role})}, via="token")
    tenant_wide = {"project:create", "secrets:manage", "members:manage"}  # need a role in every project
    assert {perm for perm in PERMISSIONS if p.can(perm, "p1")} == MATRIX[role] - tenant_wide  # type: ignore[arg-type]
    assert not any(p.can(perm, "p2") for perm in ("stack:read", "stack:edit", "stack:run", "deploy"))  # type: ignore[arg-type]


def test_operator_does_not_edit_and_editor_does_not_deploy():
    both = Principal("u", "t", {"p1": frozenset({"editor", "operator"})}, via="token")
    assert both.can("stack:edit", "p1") and both.can("deploy", "p1")
    assert not Principal("u", "t", {"p1": frozenset({"operator"})}, via="token").can("stack:edit", "p1")
    assert not Principal("u", "t", {"p1": frozenset({"editor"})}, via="token").can("deploy", "p1")


def test_a_project_one_cannot_see_is_not_found_and_one_without_the_role_is_forbidden():
    viewer = Principal("u", "t", {"p1": frozenset({"viewer"})}, via="token")
    with pytest.raises(ProblemError) as hidden:
        viewer.check("stack:read", "p2", "Stack not found")
    assert (hidden.value.status, hidden.value.title) == (404, "Stack not found")
    with pytest.raises(ProblemError) as forbidden:
        viewer.check("stack:edit", "p1", "Stack not found")
    assert forbidden.value.status == 403 and "editor" in forbidden.value.detail
    with pytest.raises(ProblemError) as tenant_wide:
        viewer.check("secrets:manage")
    assert tenant_wide.value.status == 403 and "every project" in tenant_wide.value.detail


# --- tokens ----------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def issuer() -> TestIssuer:
    return TestIssuer()


def test_a_good_token_gives_its_claims(issuer):
    assert issuer.verifier().verify(issuer.token("alice", email="a@x.test"))["sub"] == "alice"


def _reason(issuer: TestIssuer, token: str) -> str:
    with pytest.raises(TokenRejected) as exc:
        issuer.verifier().verify(token)
    return exc.value.reason


def test_rejected_tokens(issuer):
    now = int(time.time())
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    unsigned = jwt.encode(issuer.claims("alice"), None, algorithm="none", headers={"kid": issuer.kid})
    cases: dict[str, str] = {
        "malformed": "not-a-jwt",
        "bad signature": issuer.token("alice", key=other),
        "alg none": unsigned,
        "wrong issuer": issuer.token("alice", iss="https://evil.test"),
        "wrong audience": issuer.token("alice", aud="another-api"),
        "expired": issuer.token("alice", exp=now - 120, iat=now - 600),
        "unknown kid": issuer.token("alice", kid="k-unknown"),
        "ES256 not offered": issuer.token("alice", key=ec.generate_private_key(ec.SECP256R1()), alg="ES256"),
    }
    reasons = {name: _reason(issuer, token) for name, token in cases.items()}
    assert reasons["alg none"].startswith("algorithm 'none'") and reasons["ES256 not offered"].startswith("algorithm 'ES256'")
    assert reasons["bad signature"] == "InvalidSignatureError" and reasons["unknown kid"] == "unknown signing key"
    assert reasons["wrong issuer"] == "InvalidIssuerError" and reasons["wrong audience"] == "InvalidAudienceError"
    assert reasons["expired"] == "ExpiredSignatureError" and reasons["malformed"] == "malformed"
    # HS256 with the issuer's public key as the HMAC secret (algorithm confusion), forged by hand as an attacker would.
    assert _reason(issuer, _hs256_with_public_key(issuer)).startswith("algorithm 'HS256'")


def _hs256_with_public_key(issuer: TestIssuer) -> str:
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    pem = issuer.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    signing_input = (
        b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": issuer.kid}).encode()) + "." + b64(json.dumps(issuer.claims("alice")).encode())
    )
    return signing_input + "." + b64(hmac.new(pem, signing_input.encode(), hashlib.sha256).digest())


def test_required_claims(issuer):
    for missing in ("exp", "iat", "sub"):
        claims = issuer.claims("alice")
        del claims[missing]
        token = jwt.encode(claims, issuer.key, algorithm="RS256", headers={"kid": issuer.kid})
        assert _reason(issuer, token) == "MissingRequiredClaimError", missing


def test_an_unknown_kid_refreshes_the_key_set_at_most_once_per_cooldown(issuer):
    fresh = TestIssuer()
    verifier = fresh.verifier()
    verifier.verify(fresh.token("alice"))
    before = fresh.client.fetches
    for _ in range(5):
        with pytest.raises(TokenRejected):
            verifier.verify(fresh.token("alice", kid="nope"))
    assert fresh.client.fetches - before <= 1


def test_an_unreachable_key_set_is_unavailable_not_invalid(issuer):
    fresh = TestIssuer()

    def down() -> Any:
        raise jwt.PyJWKClientConnectionError("connection refused")

    fresh.client.fetch_data = down  # type: ignore[method-assign]
    with pytest.raises(IssuerUnavailable):
        fresh.verifier().verify(fresh.token("alice"))


# --- discovery -------------------------------------------------------------------------------------------------------


class _Response:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self.doc


def _discover(monkeypatch, doc: dict[str, Any], issuer: str = ISSUER) -> auth.OidcVerifier:
    monkeypatch.setattr(auth.httpx, "get", lambda url, **kw: _Response(doc))
    return discover(issuer, AUDIENCE)


def test_discovery(monkeypatch):
    good = {"issuer": ISSUER, "jwks_uri": f"{ISSUER}/certs", "id_token_signing_alg_values_supported": ["HS256", "RS256", "ES256"]}
    assert _discover(monkeypatch, good).algorithms == ["RS256", "ES256"]  # HMAC never, even when offered
    for bad, message in [
        (good | {"issuer": "https://other.test"}, "another issuer"),
        (good | {"jwks_uri": "http://issuer.test/certs"}, "https jwks_uri"),
        (good | {"id_token_signing_alg_values_supported": ["HS256", "none"]}, "offers none of"),
    ]:
        with pytest.raises(ValueError, match=message):
            _discover(monkeypatch, bad)
    with pytest.raises(ValueError, match="https URL"):
        _discover(monkeypatch, good, "http://issuer.test")


# --- local mode ------------------------------------------------------------------------------------------------------


def test_local_mode_accepts_loopback_and_the_configured_proxies_only():
    policy = LocalPolicy.from_setting("172.30.0.0/16")
    assert all(policy.allows(h) for h in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1", "172.30.4.5"))
    assert not any(policy.allows(h) for h in ("10.0.0.5", "192.168.1.10", "testclient", "", None, "::ffff:10.0.0.5"))
    assert not LocalPolicy.from_setting("").allows("172.30.4.5")


# --- the CLI's token ---------------------------------------------------------------------------------------------------


def test_the_cli_sends_its_token_over_https_or_to_this_machine_only():
    env = {"IAKARE_API_TOKEN": "t0k", "IAKARE_API_TENANT": "acme"}
    assert auth_headers("https://iakare.example/api", env) == {"Authorization": "Bearer t0k", "X-Iakare-Tenant": "acme"}
    assert auth_headers("http://127.0.0.1:8000", env)["Authorization"] == "Bearer t0k"
    with pytest.raises(ApiError, match="https"):
        auth_headers("http://iakare.example", env)
    assert auth_headers("http://iakare.example", {}) == {}
