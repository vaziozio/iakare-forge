"""Studio sign-in in the browser (ADR-0054): the API is the Backend-for-Frontend of RFC 10017 §6.1.

- The API is a confidential client of the configured issuer. It runs the authorization code flow with PKCE (S256),
  `state` and `nonce`, exchanges the code itself (client secret), and verifies the ID token.
- The browser never sees a token from the identity provider. It gets a random session token in a cookie that is
  `Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`, without `Domain`, with the `__Host-Http-` prefix.
- Only the token's SHA-256 is stored (`browser_sessions`). The session has an absolute lifetime and an idle timeout.
  Roles are read from memberships on every request, so a revoked role ends access at the next request.
- CSRF (§6.1.3.3): a request authenticated by the cookie must carry `X-Iakare-Client: studio`. A cross-site page cannot
  add that header without a CORS preflight, which this API answers only for its configured origins. SameSite=Strict
  is the second barrier.
- The short login state (state, nonce, PKCE verifier, where to return) travels in a second cookie, encrypted and
  authenticated with a key derived from the secret-store master key, valid for 10 minutes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from iakare_api.config import Settings
from iakare_api.models import BrowserSession, utcnow

log = logging.getLogger("iakare.auth")

SESSION_COOKIE = "__Host-Http-iakare-session"
LOGIN_COOKIE = "__Host-Http-iakare-login"
CLIENT_HEADER = "x-iakare-client"
CLIENT_VALUE = "studio"
LOGIN_TTL_S = 600
TOUCH_EVERY = timedelta(minutes=1)
ID_TOKEN_CLAIMS = ["exp", "iat", "iss", "aud", "sub"]
NEXT_MAX = 500


class LoginFailed(Exception):
    """The sign-in could not complete. `reason` is logged (never a token or code); the browser gets a generic page."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Endpoints:
    authorization: str
    token: str
    end_session: str | None


def endpoints(settings: Settings, verifier: Any) -> Endpoints | None:
    """The issuer's endpoints when browser sign-in is configured and the issuer publishes them, else None."""
    if settings.auth_mode != "oidc" or not settings.oidc_client_id or verifier is None:
        return None
    if not settings.oidc_client_secret or not settings.public_url or not _master(settings):
        return None
    auth, token = getattr(verifier, "authorization_endpoint", None), getattr(verifier, "token_endpoint", None)
    if not auth or not token:
        return None
    return Endpoints(auth, token, getattr(verifier, "end_session_endpoint", None))


def redirect_uri(settings: Settings) -> str:
    return str(settings.public_url).rstrip("/") + "/auth/callback"


def safe_next(value: str | None) -> str:
    """Where to return after sign-in: a path of this site only (no scheme, no host, no `//`, no backslash)."""
    if not value or len(value) > NEXT_MAX or not value.startswith("/") or value.startswith("//"):
        return "/"
    if "\\" in value or any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return "/"
    return value


def _master(settings: Settings) -> str | None:
    raw = settings.secrets_master_key.get_secret_value() if settings.secrets_master_key else ""
    first = raw.split(",")[0].strip()
    return first or None


def _login_cipher(settings: Settings) -> Fernet:
    """A key for the login cookie only, derived from the master key (never the master key itself)."""
    master = _master(settings)
    if master is None:
        raise LoginFailed("no master key")
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"iakare-forge browser login v1").derive(master.encode())
    return Fernet(base64.urlsafe_b64encode(derived))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def start(settings: Settings, ends: Endpoints, next_path: str | None) -> tuple[str, str]:
    """The authorization URL to send the browser to, and the encrypted login state for its cookie."""
    state, nonce, code_verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id,
        "redirect_uri": redirect_uri(settings),
        "scope": settings.oidc_scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(code_verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    url = ends.authorization + ("&" if "?" in ends.authorization else "?") + urlencode(params)
    sealed = _login_cipher(settings).encrypt(
        json.dumps({"s": state, "n": nonce, "v": code_verifier, "next": safe_next(next_path)}).encode()
    )
    return url, sealed.decode()


def finish(
    settings: Settings,
    verifier: Any,
    ends: Endpoints,
    login_cookie: str | None,
    code: str | None,
    state: str | None,
    transport: httpx.BaseTransport | None = None,
) -> tuple[dict[str, Any], str]:
    """Check the callback against the login state, exchange the code, verify the ID token. Returns (claims, next)."""
    if not login_cookie or not code or not state:
        raise LoginFailed("missing code, state or login cookie")
    try:
        data = json.loads(_login_cipher(settings).decrypt(login_cookie.encode(), ttl=LOGIN_TTL_S))
    except (InvalidToken, ValueError) as exc:
        raise LoginFailed("login state expired or not ours") from exc
    if not hmac.compare_digest(str(state), str(data.get("s", ""))):
        raise LoginFailed("state mismatch")
    secret = settings.oidc_client_secret.get_secret_value() if settings.oidc_client_secret else ""
    try:
        with httpx.Client(timeout=10.0, follow_redirects=False, transport=transport) as client:
            response = client.post(
                ends.token,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri(settings),
                    "code_verifier": data["v"],
                },
                auth=(str(settings.oidc_client_id), secret),
                headers={"Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise LoginFailed(f"token endpoint unreachable: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise LoginFailed(f"token endpoint answered {response.status_code}")
    try:
        id_token = response.json().get("id_token")
    except ValueError as exc:
        raise LoginFailed("token endpoint answered no JSON") from exc
    if not isinstance(id_token, str):
        raise LoginFailed("no id_token (is the openid scope allowed for this client?)")
    return verify_id_token(verifier, id_token, str(settings.oidc_client_id), str(data["n"])), str(data["next"])


def verify_id_token(verifier: Any, token: str, client_id: str, nonce: str) -> dict[str, Any]:
    """OpenID Connect Core §3.1.3.7: issuer, audience (this client), signature with an allowed algorithm, expiry,
    nonce, and `azp` when there are several audiences."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise LoginFailed("malformed id_token") from exc
    if header.get("alg") not in verifier.algorithms:
        raise LoginFailed("id_token algorithm not allowed")
    try:
        key = verifier.jwks.get_signing_key_from_jwt(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            key.key,
            algorithms=verifier.algorithms,
            audience=client_id,
            issuer=verifier.issuer,
            leeway=30,
            options={"require": ID_TOKEN_CLAIMS},
        )
    except jwt.PyJWTError as exc:
        raise LoginFailed(f"id_token rejected: {type(exc).__name__}") from exc
    audiences = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    if len(audiences) > 1 and claims.get("azp") != client_id:
        raise LoginFailed("id_token azp is not this client")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise LoginFailed("nonce mismatch")
    if not isinstance(claims.get("sub"), str) or not 0 < len(claims["sub"]) <= 255:
        raise LoginFailed("bad subject")
    return claims


def end_session_url(settings: Settings, ends: Endpoints | None) -> str:
    """Where the browser goes after signing out: the issuer's logout (RP-initiated), else the studio."""
    home = str(settings.public_url or "").rstrip("/") + "/"
    if ends is None or ends.end_session is None:
        return "/"
    params = {"client_id": settings.oidc_client_id, "post_logout_redirect_uri": home}
    return ends.end_session + ("&" if "?" in ends.end_session else "?") + urlencode(params)


# --- Sessions ------------------------------------------------------------------------------------------------------


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(session: Session, settings: Settings, user_id: str) -> str:
    """A new session for this user; returns the token for the cookie (shown once, stored as a hash)."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    session.add(
        BrowserSession(
            token_hash=_digest(token),
            user_id=user_id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=settings.browser_session_hours),
        )
    )
    session.commit()
    return token


def _aware(value: Any) -> Any:
    return value if value.tzinfo is not None else value.replace(tzinfo=utcnow().tzinfo)  # SQLite returns naive UTC


def user_of(session: Session, settings: Settings, token: str) -> str | None:
    """The user of a live session, or None (unknown, signed out, past its lifetime or idle too long)."""
    row = session.scalar(select(BrowserSession).where(BrowserSession.token_hash == _digest(token)))
    if row is None or row.revoked_at is not None:
        return None
    now = utcnow()
    if _aware(row.expires_at) <= now or _aware(row.last_seen_at) + timedelta(minutes=settings.browser_session_idle_minutes) <= now:
        return None
    if now - _aware(row.last_seen_at) >= TOUCH_EVERY:
        row.last_seen_at = now
        session.commit()
    return row.user_id


def revoke(session: Session, token: str) -> bool:
    row = session.scalar(select(BrowserSession).where(BrowserSession.token_hash == _digest(token)))
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = utcnow()
    session.commit()
    return True


def purge(session: Session, keep: timedelta = timedelta(days=1)) -> int:
    """Delete sessions that ended more than `keep` ago (expired or signed out)."""

    cutoff = utcnow() - keep
    result = session.execute(delete(BrowserSession).where(or_(BrowserSession.expires_at < cutoff, BrowserSession.revoked_at < cutoff)))
    session.commit()
    return int(getattr(result, "rowcount", 0) or 0)
