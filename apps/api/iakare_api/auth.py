"""Who is calling, and what they may do (ADR-0032, phase A2).

- `local` mode: one fixed user, admin of every project of the configured tenant, for loopback clients only. The check
  is here, in the API, so a server bound to 0.0.0.0 by mistake still refuses other machines.
- `oidc` mode: `Authorization: Bearer <JWT>` from one configured issuer, verified against its published keys with a
  fixed list of asymmetric algorithms. Roles come from the `memberships` table, never from token claims.

Every route declares one permission with `require(...)`; a test walks the route table and fails on a route without
one. A project the caller is not a member of answers 404, like one that does not exist.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

import httpx
import jwt
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from iakare_api import app_keys, browser_login
from iakare_api.app_keys import ANONYMOUS, KeyGrant
from iakare_api.db import release
from iakare_api.errors import ProblemError
from iakare_api.models import AppKey, EvalDataset, Membership, User
from iakare_api.services import get_project, get_stack

log = logging.getLogger("iakare.auth")

LOCAL_USER = "local-user"
Role = Literal["viewer", "editor", "operator", "admin"]
ROLES: tuple[Role, ...] = ("viewer", "editor", "operator", "admin")
ANY: frozenset[Role] = frozenset(ROLES)
EDIT: frozenset[Role] = frozenset({"editor", "admin"})

Permission = Literal[
    "tenant:read",  # any role, anywhere in the tenant: catalog, project list (filtered), validation results
    "tenant:design",  # editor somewhere: wizard, validation, connection checks, secret names, new designs
    "project:create",  # editor or admin of every project
    "project:manage",  # admin in the project: make it inactive (hidden from lists) or active again
    "secrets:manage",  # admin of every project
    "members:manage",  # admin of every project: grant and remove roles (ADR-0055)
    "stack:read",  # any role in the stack's project
    "stack:edit",  # editor in the project: designs, documents, datasets, evaluations, Ask as
    "stack:run",  # editor in the project: the data plane until application keys (phase A3)
    "deploy",  # operator in the project: plans, approval, apply, verify. Operator does not include editor.
]
# What an application key may do (ADR-0051): run its app and see it in the catalog.
KEY_PERMISSIONS: frozenset[str] = frozenset({"tenant:read", "stack:run"})
KEY_PATH = "/runtime/v1/"
# permission -> (where the role must be held, which roles grant it)
#   tenant: in any project or for every project; tenant-wide: for every project; project: in the resource's project
PERMISSIONS: dict[str, tuple[Literal["tenant", "tenant-wide", "project"], frozenset[Role]]] = {
    "tenant:read": ("tenant", ANY),
    "tenant:design": ("tenant", EDIT),
    "project:create": ("tenant-wide", EDIT),
    "project:manage": ("project", frozenset({"admin"})),
    "secrets:manage": ("tenant-wide", frozenset({"admin"})),
    "members:manage": ("tenant-wide", frozenset({"admin"})),
    "stack:read": ("project", ANY),
    "stack:edit": ("project", EDIT),
    "stack:run": ("project", EDIT),
    "deploy": ("project", frozenset({"operator", "admin"})),
}


@dataclass(frozen=True)
class Principal:
    """The caller of one request: a user of one tenant, with roles per project (key None: every project)."""

    user_id: str
    tenant: str
    roles: Mapping[str | None, frozenset[Role]]
    via: str  # local | token | session (studio sign-in, ADR-0054) | app-key
    # ADR-0051: set for an application key, which holds no role: it runs one design and lists it, nothing else
    app_key: KeyGrant | None = None

    def roles_in(self, project_id: str | None) -> frozenset[Role]:
        everywhere = self.roles.get(None, frozenset())
        return everywhere | self.roles.get(project_id, frozenset()) if project_id else everywhere

    def can(self, permission: Permission, project_id: str | None = None) -> bool:
        if self.app_key is not None:
            if permission not in KEY_PERMISSIONS:
                return False
            return PERMISSIONS[permission][0] != "project" or project_id == self.app_key.project_id
        where, granted = PERMISSIONS[permission]
        if where == "project":
            return bool(self.roles_in(project_id) & granted)
        if where == "tenant-wide":
            return bool(self.roles_in(None) & granted)
        return any(roles & granted for roles in self.roles.values())

    def visible(self, project_id: str) -> bool:
        if self.app_key is not None:
            return project_id == self.app_key.project_id
        return bool(self.roles_in(project_id))

    def check(self, permission: Permission, project_id: str | None = None, not_found: str = "Not found") -> None:
        """404 when the project is not visible (as if it did not exist), 403 when it is but the role is missing."""
        where, granted = PERMISSIONS[permission]
        if where == "project" and not self.visible(str(project_id)):
            raise ProblemError(404, not_found)
        if not self.can(permission, project_id):
            if self.app_key is not None:
                raise ProblemError(403, "Forbidden", "An application key only runs its app.")
            needed = " or ".join(sorted(granted - {"admin"}) or ["admin"])
            scope = "every project" if where == "tenant-wide" else "this project" if where == "project" else "a project"
            raise ProblemError(403, "Forbidden", f"This needs the {needed} role in {scope}.")


# --- OIDC ---------------------------------------------------------------------------------------------------------

ALLOWED_ALGORITHMS = ("RS256", "ES256", "PS256")  # asymmetric only: never `none`, never HMAC
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub"]


class TokenRejected(Exception):
    """The token is not acceptable. `reason` is logged (never the token); the client gets a generic 401."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class IssuerUnavailable(Exception):
    """The issuer's keys could not be fetched: 503, not 401, so a client does not drop a good token."""


@dataclass
class OidcVerifier:
    issuer: str
    audience: str
    algorithms: list[str]
    jwks: jwt.PyJWKClient
    # ADR-0054: from the discovery document, for sign-in in the browser; None when the issuer does not publish them
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    end_session_endpoint: str | None = None

    def verify(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise TokenRejected("malformed") from exc
        # The algorithm is ours to choose, not the token's: check it before any key lookup.
        if header.get("alg") not in self.algorithms:
            raise TokenRejected(f"algorithm {str(header.get('alg'))[:16]!r} not allowed")
        try:
            key = self.jwks.get_signing_key_from_jwt(token)
        except jwt.PyJWKClientConnectionError as exc:
            raise IssuerUnavailable(str(exc)) from exc
        except jwt.PyJWTError as exc:
            raise TokenRejected("unknown signing key") from exc
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=self.algorithms,
                audience=self.audience,
                issuer=self.issuer,
                leeway=30,
                options={"require": REQUIRED_CLAIMS},
            )
        except jwt.PyJWTError as exc:
            raise TokenRejected(type(exc).__name__) from exc
        if not isinstance(claims.get("sub"), str) or not 0 < len(claims["sub"]) <= 255:
            raise TokenRejected("bad subject")
        return claims


def discover(issuer: str, audience: str, timeout: float = 5.0) -> OidcVerifier:
    """Read the issuer's discovery document (https only) and build the verifier. Raises ValueError on any mismatch."""
    if not issuer.startswith("https://"):
        raise ValueError("IAKARE_OIDC_ISSUER must be an https URL")
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    response = httpx.get(url, timeout=timeout, follow_redirects=False)
    response.raise_for_status()
    doc = response.json()
    if doc.get("issuer") != issuer:
        raise ValueError("the discovery document names another issuer")
    jwks_uri = doc.get("jwks_uri")
    if not isinstance(jwks_uri, str) or not jwks_uri.startswith("https://"):
        raise ValueError("the discovery document has no https jwks_uri")
    offered = doc.get("id_token_signing_alg_values_supported") or []
    algorithms = [a for a in ALLOWED_ALGORITHMS if a in offered]
    if not algorithms:
        raise ValueError(f"the issuer offers none of {', '.join(ALLOWED_ALGORITHMS)}")
    jwks = jwt.PyJWKClient(jwks_uri, cache_jwk_set=True, lifespan=300, timeout=int(timeout))

    def endpoint(name: str) -> str | None:
        value = doc.get(name)
        return value if isinstance(value, str) and value.startswith("https://") else None  # https only, else unused

    return OidcVerifier(
        issuer=issuer,
        audience=audience,
        algorithms=algorithms,
        jwks=jwks,
        authorization_endpoint=endpoint("authorization_endpoint"),
        token_endpoint=endpoint("token_endpoint"),
        end_session_endpoint=endpoint("end_session_endpoint"),
    )


# --- Resolving the caller -----------------------------------------------------------------------------------------

LOOPBACK = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))


@dataclass(frozen=True)
class LocalPolicy:
    trusted: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = field(default=LOOPBACK)

    @classmethod
    def from_setting(cls, proxies: str) -> LocalPolicy:
        extra = tuple(ipaddress.ip_network(p.strip(), strict=False) for p in proxies.split(",") if p.strip())
        return cls(LOOPBACK + extra)

    def allows(self, host: str | None) -> bool:
        try:
            address = ipaddress.ip_address(host or "")
        except ValueError:
            return False
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return any(address in net for net in self.trusted)


def _bearer(request: Request) -> str:
    value = request.headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ProblemError(401, "Authentication required", headers={"WWW-Authenticate": 'Bearer realm="iakare"'})
    return token.strip()


def _user(session: Session, issuer: str, claims: dict[str, Any]) -> User:
    """The user of these claims, created on first sight (no role: that comes from a grant)."""
    # ADR-0055: an email the provider marks unverified is not kept (an admin finds people by email to give them a role)
    email = claims.get("email") if isinstance(claims.get("email"), str) and claims.get("email_verified") is not False else None
    name = claims.get("name") if isinstance(claims.get("name"), str) else None
    for _ in range(2):
        user = session.scalar(select(User).where(User.issuer == issuer, User.subject == claims["sub"]))
        if user is None:
            try:
                user = User(issuer=issuer, subject=claims["sub"], email=(email or "")[:320] or None, name=(name or "")[:200] or None)
                session.add(user)
                session.commit()
            except IntegrityError:  # created meanwhile by a concurrent request
                session.rollback()
                continue
        elif (email and user.email != email[:320]) or (name and user.name != name[:200]):
            user.email, user.name = (email or user.email or "")[:320] or None, (name or user.name or "")[:200] or None
            session.commit()
        return user
    raise ProblemError(503, "Try again")


def roles_of(rows: list[Membership], tenant: str) -> dict[str | None, frozenset[Role]]:
    out: dict[str | None, set[Role]] = {}
    for row in rows:
        if row.tenant_id == tenant and row.role in ROLES:
            out.setdefault(row.project_id, set()).add(row.role)
    return {k: frozenset(v) for k, v in out.items()}


TENANT_HEADER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def current_principal(request: Request) -> Principal:
    """The caller, cached on the request (a route may ask for it through several dependencies)."""
    cached: Principal | None = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    settings = request.app.state.settings
    key = _app_key_token(request)
    if settings.auth_mode == "local" and not request.app.state.local_policy.allows(request.client.host if request.client else None):
        raise ProblemError(403, "Local mode", "The API runs without authentication and accepts loopback clients only.")
    if key is not None:
        principal = _key_principal(request, key)
    elif settings.auth_mode == "local":
        principal = Principal(LOCAL_USER, settings.tenant_id, {None: frozenset({"admin"})}, via="local")
    elif not request.headers.get("authorization") and request.cookies.get(browser_login.SESSION_COOKIE):
        principal = _session_principal(request, str(request.cookies.get(browser_login.SESSION_COOKIE)))
    else:
        principal = _token_principal(request)
    request.state.principal = principal
    return principal


def _app_key_token(request: Request) -> str | None:
    """An application key in `Authorization: Bearer`, in either mode; a JWT or no header gives None."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and app_keys.is_app_key(token) else None


def _key_principal(request: Request, key: str) -> Principal:
    if not request.url.path.startswith(KEY_PATH):
        raise ProblemError(403, "Forbidden", "Application keys work only on /runtime/v1.")
    with request.app.state.db.auth() as session:
        try:
            row = app_keys.authenticate(session, key)
        except app_keys.KeyRejected as exc:
            log.info("application key rejected: %s", exc.reason)
            raise ProblemError(401, "Invalid key", headers={"WWW-Authenticate": 'Bearer error="invalid_token"'}) from exc
        grant = KeyGrant(row.id, row.project_id, row.stack_id, row.assert_principal)
        tenant = row.tenant_id
        app_keys.check_rate(session, grant.key_id, row.rate_per_minute)  # shared by every replica (ADR-0057)
    with request.app.state.db.tenant(tenant) as session:
        current = session.get(AppKey, grant.key_id)
        if current is not None:
            app_keys.touch(session, current)
    return Principal(f"app-key:{grant.key_id}", tenant, {}, via="app-key", app_key=grant)


def _token_principal(request: Request) -> Principal:
    token = _bearer(request)
    verifier: OidcVerifier | None = request.app.state.verifier
    if verifier is None:
        raise ProblemError(503, "Identity provider unavailable", "The issuer's discovery document was not read at startup.")
    try:
        claims = verifier.verify(token)
    except TokenRejected as exc:
        log.info("bearer token rejected: %s", exc.reason)
        raise ProblemError(401, "Invalid token", headers={"WWW-Authenticate": 'Bearer error="invalid_token"'}) from exc
    except IssuerUnavailable as exc:
        log.warning("issuer keys unavailable: %s", exc)
        raise ProblemError(503, "Identity provider unavailable") from exc
    with request.app.state.db.auth() as session:
        user = _user(session, verifier.issuer, claims)
        rows = list(session.scalars(select(Membership).where(Membership.user_id == user.id)))
    return _member_principal(request, user.id, rows, "token")


def _session_principal(request: Request, token: str) -> Principal:
    """ADR-0054: the studio's session cookie. A request it authenticates must name the studio in X-Iakare-Client, a
    header a cross-site page cannot add without a CORS preflight (CSRF, RFC 10017 §6.1.3.3)."""
    if request.headers.get(browser_login.CLIENT_HEADER) != browser_login.CLIENT_VALUE:
        raise ProblemError(403, "Forbidden", "A request signed in with the studio's session must send X-Iakare-Client: studio.")
    with request.app.state.db.auth() as session:
        user_id = browser_login.user_of(session, request.app.state.settings, token)
        if user_id is None:
            raise ProblemError(401, "Session ended", "Sign in again.", headers={"WWW-Authenticate": 'Bearer realm="iakare"'})
        rows = list(session.scalars(select(Membership).where(Membership.user_id == user_id)))
    return _member_principal(request, user_id, rows, "session")


def _member_principal(request: Request, user_id: str, rows: list[Membership], via: str) -> Principal:
    """The principal of a signed-in person in the tenant the request names (or their only one)."""
    tenants = sorted({r.tenant_id for r in rows})
    asked = request.headers.get("x-iakare-tenant")
    if asked is not None and not TENANT_HEADER.match(asked):
        raise ProblemError(422, "Invalid tenant", "X-Iakare-Tenant must be 1-64 characters of [A-Za-z0-9._-].")
    if not tenants or (asked is not None and asked not in tenants):
        raise ProblemError(403, "No access", "This user has no role here. An admin grants one.")
    if asked is None and len(tenants) > 1:
        raise ProblemError(400, "Tenant required", "This user belongs to several tenants: send X-Iakare-Tenant.")
    tenant = asked or tenants[0]
    return Principal(user_id, tenant, roles_of(rows, tenant), via=via)


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def get_session(request: Request, principal: CurrentPrincipal) -> Iterator[Session]:
    """The request's database session: the caller's tenant (row-level security on PostgreSQL), actor and `via`."""
    with request.app.state.db.tenant(principal.tenant, principal.user_id, principal.via) as s:
        yield s


SessionDep = Annotated[Session, Depends(get_session)]


def project_of(path: Mapping[str, Any], session: Session, tenant: str) -> tuple[str, str]:
    """The project a route's resource belongs to, and the 404 title the route uses for it."""
    if "stack_id" in path:
        return get_stack(session, tenant, str(path["stack_id"])).project_id, "Stack not found"
    if "project_id" in path:
        return get_project(session, tenant, str(path["project_id"])).id, "Project not found"
    if "dataset_id" in path:
        row = session.get(EvalDataset, str(path["dataset_id"]))
        if row is None or row.tenant_id != tenant:
            raise ProblemError(404, "Dataset not found")
        return get_stack(session, tenant, row.stack_id).project_id, "Dataset not found"
    raise RuntimeError("a project permission on a route without stack_id, project_id or dataset_id")


def require(permission: Permission) -> Callable[..., Principal]:
    """The dependency every route declares. Project permissions resolve the project from the path."""
    where, _ = PERMISSIONS[permission]
    dependency: Callable[..., Principal]
    if where == "project":

        def project_dependency(request: Request, principal: CurrentPrincipal, session: SessionDep) -> Principal:
            project_id, not_found = project_of(request.path_params, session, principal.tenant)
            if principal.app_key is not None and request.path_params.get("stack_id") != principal.app_key.stack_id:
                release(session)
                raise ProblemError(404, not_found)  # another design of the same project: as if it did not exist
            # Back to the pool at once: dependencies run in threads, and a connection held here until the route body
            # starts made threads wait for connections while the routes holding them waited for threads.
            release(session)
            principal.check(permission, project_id, not_found)
            return principal

        dependency = project_dependency
    else:

        def tenant_dependency(principal: CurrentPrincipal) -> Principal:
            principal.check(permission)
            return principal

        dependency = tenant_dependency
    setattr(dependency, "permission", permission)  # noqa: B010 - read by the route-table test
    return dependency


TenantRead = Annotated[Principal, Depends(require("tenant:read"))]
TenantDesign = Annotated[Principal, Depends(require("tenant:design"))]
NewProject = Annotated[Principal, Depends(require("project:create"))]
ProjectManage = Annotated[Principal, Depends(require("project:manage"))]
SecretsManage = Annotated[Principal, Depends(require("secrets:manage"))]
MembersManage = Annotated[Principal, Depends(require("members:manage"))]
StackRead = Annotated[Principal, Depends(require("stack:read"))]
StackEdit = Annotated[Principal, Depends(require("stack:edit"))]
StackRun = Annotated[Principal, Depends(require("stack:run"))]
Deploy = Annotated[Principal, Depends(require("deploy"))]

END_USER = re.compile(r"^[A-Za-z0-9._@-]{1,120}$")


def end_user(
    request: Request,
    principal: CurrentPrincipal,
    session: SessionDep,
    x_iakare_principal: Annotated[str | None, Header()] = None,
) -> str:
    """The end user whose document access applies (spec 11). Local mode: the header, else `local-user`. OIDC mode: the
    signed-in user, or, for an editor of the project only, the user named in the header (*Ask as*)."""
    value = x_iakare_principal.strip() if x_iakare_principal is not None else None
    if value is not None and not END_USER.match(value):
        raise ProblemError(422, "Invalid principal", "X-Iakare-Principal must be 1-120 characters of [A-Za-z0-9._@-].")
    if principal.app_key is not None:  # ADR-0051: the end user is the application's claim, only if the key allows it
        if value is None or value == ANONYMOUS:
            return ANONYMOUS
        if not principal.app_key.assert_principal:
            raise ProblemError(403, "Forbidden", "This application key cannot name the end user (assertPrincipal is off).")
        return value
    if principal.via == "local":
        return value or LOCAL_USER
    if value is None or value == principal.user_id:
        return principal.user_id
    project_id, not_found = project_of(request.path_params, session, principal.tenant)
    principal.check("stack:edit", project_id, not_found)  # Ask as needs editor
    return value


EndUser = Annotated[str, Depends(end_user)]


def asked_as(principal: Principal, end_user: str) -> str | None:
    """ADR-0052: the studio user behind an *Ask as* request (a person running it as another end user); None for a
    request as oneself and for application keys, whose asserted end user is recorded with the key."""
    if principal.app_key is not None or end_user == principal.user_id:
        return None
    return principal.user_id
