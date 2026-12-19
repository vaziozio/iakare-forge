"""Studio sign-in in the browser (ADR-0054): /auth/login, /auth/callback, /auth/logout and /auth/me.

These routes sit outside /api/v1 and declare no permission: they are how a person gets one. Each does its own check
(the login state, the session cookie and the X-Iakare-Client header). Nothing here returns or logs a token or code.
"""

from __future__ import annotations

import logging
import re
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import select

from iakare_api import browser_login
from iakare_api.auth import LOCAL_USER, TENANT_HEADER, _token_principal, _user, current_principal, roles_of
from iakare_api.errors import ProblemError
from iakare_api.idempotency import IdempotentRoute
from iakare_api.models import Membership, Tenant, User
from iakare_api.services import audit

log = logging.getLogger("iakare.auth")
router = APIRouter(prefix="/auth", tags=["auth"], route_class=IdempotentRoute)
ERROR_CODE = re.compile(r"^[a-z_]{1,40}$")


def _ends(request: Request) -> browser_login.Endpoints | None:
    return browser_login.endpoints(request.app.state.settings, request.app.state.verifier)


def _secure_cookie(response: Response, name: str, value: str, max_age: int, samesite: str) -> None:
    response.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite=samesite)  # type: ignore[arg-type]


def _drop_cookie(response: Response, name: str, samesite: str) -> None:
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite=samesite)  # type: ignore[arg-type]


def _audit(request: Request, user_id: str, action: str) -> None:
    """Sign-in and sign-out go to the audit log of every tenant the person has a role in (no detail: no PII)."""
    db = request.app.state.db
    with db.auth() as session:
        tenants = sorted(set(session.scalars(select(Membership.tenant_id).where(Membership.user_id == user_id))))
    for tenant in tenants:
        with db.tenant(tenant, user_id, "session") as session:
            audit(session, tenant, None, action, "user", user_id)
            session.commit()


@router.get("/login")
def login(request: Request, next: Annotated[str | None, Query(max_length=browser_login.NEXT_MAX)] = None) -> Response:
    """Send the browser to the identity provider, with a fresh state, nonce and PKCE challenge."""
    ends = _ends(request)
    if ends is None:
        raise ProblemError(404, "Sign-in is not configured", "This installation has no browser sign-in (ADR-0054).")
    url, sealed = browser_login.start(request.app.state.settings, ends, next)
    response = RedirectResponse(url, status_code=302)
    # Lax: the identity provider sends the browser back with a top-level cross-site GET, which must carry it.
    _secure_cookie(response, browser_login.LOGIN_COOKIE, sealed, browser_login.LOGIN_TTL_S, "lax")
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/callback")
def callback(
    request: Request,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=512)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> Response:
    """Finish the sign-in: check the state, exchange the code, verify the ID token, start a session."""
    settings, ends = request.app.state.settings, _ends(request)
    if ends is None:
        raise ProblemError(404, "Sign-in is not configured")
    failed = RedirectResponse("/#signin=failed", status_code=302)
    _drop_cookie(failed, browser_login.LOGIN_COOKIE, "lax")
    if error is not None:
        log.info("sign-in refused by the identity provider: %s", error if ERROR_CODE.match(error) else "other")
        return failed
    try:
        claims, next_path = browser_login.finish(
            settings,
            request.app.state.verifier,
            ends,
            request.cookies.get(browser_login.LOGIN_COOKIE),
            code,
            state,
            transport=getattr(request.app.state, "oidc_transport", None),
        )
    except browser_login.LoginFailed as exc:
        log.info("sign-in failed: %s", exc.reason)
        return failed
    with request.app.state.db.auth() as session:
        user = _user(session, request.app.state.verifier.issuer, claims)
        previous = request.cookies.get(browser_login.SESSION_COOKIE)
        if previous:
            browser_login.revoke(session, previous)  # never reuse a session across sign-ins (fixation)
        token = browser_login.create(session, settings, user.id)
        user_id = user.id
    _audit(request, user_id, "auth.sign_in")
    response = RedirectResponse(next_path, status_code=302)
    _drop_cookie(response, browser_login.LOGIN_COOKIE, "lax")
    _secure_cookie(response, browser_login.SESSION_COOKIE, token, int(settings.browser_session_hours * 3600), "strict")
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/logout")
def logout(request: Request) -> Response:
    """End the studio session here, then (if the issuer offers it) at the identity provider."""
    if request.headers.get(browser_login.CLIENT_HEADER) != browser_login.CLIENT_VALUE:
        raise ProblemError(403, "Forbidden", "Send X-Iakare-Client: studio.")
    token = request.cookies.get(browser_login.SESSION_COOKIE)
    user_id = None
    if token:
        with request.app.state.db.auth() as session:
            user_id = browser_login.user_of(session, request.app.state.settings, token)
            browser_login.revoke(session, token)
    if user_id:
        _audit(request, user_id, "auth.sign_out")
    response = JSONResponse({"redirect": browser_login.end_session_url(request.app.state.settings, _ends(request))})
    _drop_cookie(response, browser_login.SESSION_COOKIE, "strict")
    return response


def _roles_out(roles: dict[str | None, frozenset[str]]) -> list[dict[str, Any]]:
    return [{"projectId": p, "role": r} for p, rs in sorted(roles.items(), key=lambda i: i[0] or "") for r in sorted(rs)]


@router.get("/me")
def me(request: Request) -> dict[str, Any]:
    """Who the studio is signed in as, with their roles; or how to sign in. Never a 401: the studio asks it first."""
    settings = request.app.state.settings
    base: dict[str, Any] = {"mode": settings.auth_mode, "signIn": _ends(request) is not None}
    if settings.auth_mode == "local":
        principal = current_principal(request)  # loopback only, as every route
        return base | {
            "signedIn": True,
            "user": {"id": LOCAL_USER, "name": None, "email": None},
            "via": "local",
            "tenant": principal.tenant,
            "tenants": [principal.tenant],
            "roles": _roles_out(dict(principal.roles)),
        }
    token = request.cookies.get(browser_login.SESSION_COOKIE)
    if request.headers.get("authorization"):
        principal = _token_principal(request)
        user_id, via = principal.user_id, "token"
    elif token and request.headers.get(browser_login.CLIENT_HEADER) == browser_login.CLIENT_VALUE:
        with request.app.state.db.auth() as session:
            found = browser_login.user_of(session, settings, token)
        if found is None:
            return base | {"signedIn": False, "sessionEnded": True}
        user_id, via = found, "session"
    else:
        return base | {"signedIn": False}
    with request.app.state.db.auth() as session:
        user = session.get(User, user_id)
        rows = list(session.scalars(select(Membership).where(Membership.user_id == user_id)))
    tenants = sorted({r.tenant_id for r in rows})
    asked = request.headers.get("x-iakare-tenant")
    tenant = asked if asked and TENANT_HEADER.match(asked) and asked in tenants else (tenants[0] if tenants else None)
    names: dict[str, str] = {}
    if len(tenants) > 1:  # ADR-0056: the studio's tenant switch shows names; only the person's own tenants
        with request.app.state.db.worker() as session:
            names = {i: n for i, n in session.execute(select(Tenant.id, Tenant.name).where(Tenant.id.in_(tenants)))}
    return base | {
        "signedIn": True,
        "user": {"id": user_id, "name": user.name if user else None, "email": user.email if user else None},
        "via": via,
        "tenant": tenant,
        "tenants": tenants,
        "tenantNames": {t: names.get(t) or t for t in tenants},
        "roles": _roles_out(dict(roles_of(rows, tenant))) if tenant else [],
    }
