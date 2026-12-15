# ADR-0032: Authentication (OIDC), project roles, application keys and PostgreSQL row-level security

- Status: accepted
- Date: 2026-12-09

## Context
Today:
- **No authentication.** Every request acts as one installation-wide tenant (`IAKARE_TENANT_ID`, default `local`) with
  the audit actor `local-user`. KNOWN_ISSUES and `docs/acceptance.md` list this as the main gap; it is why spec 18 is
  "not accepted as a whole".
- **A trusted identity header.** `X-Iakare-Principal` names the end user for document ACLs (spec 11) and for session
  values and confirmations (ADR-0017). Any client can set it to anyone.
- **Tenant isolation in the application only.** Each query filters by `tenant_id` (`get_stack`, `get_project` and
  the routers). One forgotten filter leaks across tenants. Six tables have no `tenant_id` and are reached through a
  parent: `chunks`, `document_blobs`, `index_versions`, `eval_results`, `releases`, `deployment_operations`.
- **The approver of a write action** is whoever holds the session id (BACKLOG M3-6).

The specs ask for:
- spec 08: "OIDC in shared environments, RBAC viewer/editor/operator/admin with deployment approval permission
  separate from editing. Local dev mode explicitly bound to localhost; no anonymous remote deployment.
  Tenant/project authorization every query and job; PostgreSQL RLS where feasible, cross-tenant integration tests.
  Audit actor, scope, hash, operation and result."
- spec 08 tests: cross-tenant IDs, jobs and downloads; stale approval; replay; privilege escalation.
- spec 11 and 08 (RAG): propagate the user's identity without implicit impersonation.
- spec 03: tables `tenants`, `users`, `memberships`.

Two kinds of caller must not be confused:
- **Studio users** (control plane, `/api/v1`): people who design, evaluate, approve and release.
- **Application callers** (data plane, `/runtime/v1/apps/{id}/invoke`): a customer's backend or channel, on behalf of
  *its* end users. Those end users are the principals of the document ACLs. They are usually not studio users.

## Decision

### 1. Two modes, chosen by the operator
`IAKARE_AUTH_MODE`:

| Mode | Who you are | Where it may run |
|---|---|---|
| `local` (default) | one fixed user, `local-user`, admin of every project of the tenant `IAKARE_TENANT_ID` | requests from loopback only; any other client address is refused with 403 |
| `oidc` | the user named by a verified OIDC access token | anywhere; the API refuses to start in this mode on SQLite |

Local mode keeps today's single-person experience: no login screen, nothing to configure. The loopback check is in
the API itself, not only in the bind address, so a misconfigured `--host 0.0.0.0` does not expose it. Compose already
publishes every port on `127.0.0.1`. The web container's proxy reaches the API over the Compose network, so local
mode also accepts the addresses listed in `IAKARE_LOCAL_TRUSTED_PROXIES`; Compose sets it to that network's range.

### 2. OIDC: bearer tokens checked by the API
- The API is an OAuth resource server. It accepts `Authorization: Bearer <JWT>` issued by one configured issuer
  (`IAKARE_OIDC_ISSUER`, `IAKARE_OIDC_AUDIENCE`).
- **Discovery.** At startup the API reads `{issuer}/.well-known/openid-configuration`, over https only, with a
  timeout. From it come `jwks_uri` and the signing algorithms. The issuer in that document must equal the configured
  one.
- **Verification** with PyJWT 2.15.1: MIT; PyPI, uploaded 2026-09-28; read 2026-12-09.
  - It is installed today only as an unpinned dependency of `mcp==2.3.0`.
  - Phase A2 pins `pyjwt[crypto]==2.15.1` directly in `apps/api`.
  - `PyJWKClient(jwks_uri, cache_jwk_set=True, lifespan=300, timeout=5)`. An unknown `kid` refreshes the key set at
    most once per cooldown (the library's `cooldown_duration`, 30 s).
  - `jwt.decode(token, key, algorithms=ALLOWED, audience=AUD, issuer=ISS, leeway=30,
    options={"require": ["exp", "iat", "iss", "aud", "sub"]})`.
  - `ALLOWED` is a fixed list of asymmetric algorithms (RS256, ES256, PS256) intersected with the discovery
    document. It is never taken from the token header, and `none` and HMAC are never accepted. The PyJWT docs warn
    against using the token's `alg`.
- **Identity.**
  - The user is the pair (issuer, `sub`), stored in `users` with the `email` and `name` claims for display only.
  - Roles come from the platform's own `memberships` table, never from token claims, so a misconfigured IdP group
    cannot grant admin.
  - The first admin is granted with the CLI on the server: `iakare admin grant --issuer … --sub … --role admin`.
    There is no HTTP route that grants the first admin.
- **Why bearer first.** The CLI (`iakare plan | apply | eval`), CI gates and tests call the API without a browser.
  Browser login comes in phase 4 (below) and uses the same verification. The studio stays usable in local mode
  until then.

### 3. Tenants, projects and roles
- New tables:
  - `tenants` (id, name);
  - `users` (id, issuer, subject, email, name; unique issuer+subject);
  - `memberships` (tenant, user, project or null for every project of the tenant, role).
- **Roles**, cumulative, from spec 08:

| Role | Can |
|---|---|
| viewer | read designs, versions, runs, evaluations, the dashboard and the audit log |
| editor | viewer + edit designs and save versions, upload and delete documents, run evaluations and datasets, use the Run panel (including *Ask as*, see 5), wizard and golden set |
| operator | viewer + create, **approve** and apply deployment plans, verify, roll back; manage application keys |
| admin | everything + members, secrets, tenant settings |

  - Operator does not include editor. This keeps "deployment approval permission separate from editing": a person
    who should only approve does not get the right to change the design.
  - A person can hold both roles.
  - An optional setting, `IAKARE_REQUIRE_SECOND_APPROVER`, refuses approval by the user who created the plan. It is
    off by default, so a single person can still work alone.
- **Every route declares its permission.** Each route has a typed dependency, for example
  `Depends(require("stack:edit"))`. It returns a `Principal`: user, tenant, project roles. The `tenant_id` used by
  queries comes from that `Principal`, no longer from settings.
- A test walks the app's route table and fails when a route has no permission declared. A new endpoint cannot ship
  open by accident.
- **Not found, not forbidden.** A resource of another tenant, or of a project the user is not a member of, answers
  404, never 403. This avoids confirming that the id exists.
- **Audit.**
  - `audit_events.actor` becomes the user id. Local mode keeps `local-user`.
  - A new `via` field records `studio`, `cli`, `app-key:<key id>` or `impersonating:<principal>`.
  - No token or key is ever logged.

### 4. PostgreSQL row-level security as the second barrier
The application filter stays: every query is still scoped. RLS catches the query that forgot.

**Tenant column everywhere.** A migration adds `tenant_id` to the six tables that lack it and backfills it from the
parent rows. Each policy is then a plain column comparison:
- no sub-query to a parent table;
- no race of the kind the PostgreSQL docs warn about for policies that read other rows;
- no join cost per row.

**Policies** on every tenant table:
```sql
ALTER TABLE x ENABLE ROW LEVEL SECURITY;
ALTER TABLE x FORCE ROW LEVEL SECURITY;            -- the owner is subject too
CREATE POLICY tenant_isolation ON x
  USING (tenant_id = current_setting('iakare.tenant_id', true))
  WITH CHECK (tenant_id = current_setting('iakare.tenant_id', true));
```
- `current_setting(..., true)` returns NULL when the setting is missing.
- A NULL comparison denies, so a connection that never set a tenant sees no rows and can write none. With RLS on
  and no matching policy, PostgreSQL also defaults to deny.
- `WITH CHECK` makes a write of a row for another tenant an error, not a silent success.

**Tenant per transaction.**
- At the start of each transaction, a SQLAlchemy `after_begin` event runs
  `SELECT set_config('iakare.tenant_id', :tenant, true)`.
- `is_local = true` limits it to the current transaction, so a pooled connection cannot carry one request's tenant
  into the next one.
- The tenant comes from the request's `Principal`, from the job row in the worker, or from the run in the online
  scorer.

**Database roles.**
- Migrations run as the owner role.
- The API and the worker connect as `iakare_app`: not the owner, no `BYPASSRLS`, not a superuser. Superusers and
  `BYPASSRLS` roles always bypass RLS, and table owners do unless the table forces it.
- `FORCE ROW LEVEL SECURITY` above protects the setup where one role does both.
- `python -m iakare_api.dbadmin setup` migrates as the owner and creates or updates the application role, with its
  password from `IAKARE_DB_APP_PASSWORD`. The API image runs it before starting.
- `python -m iakare_api.dbadmin doctor`, and a warning at API startup, report when the API's role can bypass RLS
  (superuser, `BYPASSRLS`) or owns the tables. It lives in the API package because the `iakare` CLI has no database
  access.

**Work across tenants.** Three background tasks start before any tenant is known.
- **Job claim:** select and lock the next jobs. These two run in a transaction that sets `iakare.scope = 'worker'`.
  - Only `jobs` has a second policy for that scope.
  - It is permissive for `SELECT` and `UPDATE` only: no insert, no delete.
  - Column grants cannot narrow the update further, because grants belong to the role and the tenant sessions of the
    same role update other job columns. The worker code updates only the scheduling columns in that scope.
  - Running the job then opens a new transaction with the job's tenant.
- **Retention purge** and **online-evaluation startup:** they iterate over `tenants` and run once per tenant.
  - `tenants` is readable in the worker scope.
  - Nothing else is.

**Known limits, from the PostgreSQL docs.**
- Unique, primary-key and foreign-key checks bypass RLS. A failed insert can therefore reveal that a hidden value
  exists (a covert channel). Ids are random UUIDs, and every unique constraint on a tenant table includes either
  `tenant_id` or an id the platform generates (a UUID, or a key built from one, such as a job's idempotency key). A
  test lists the unique constraints and fails on any other.
- `TRUNCATE` is not subject to RLS. The application role gets no `TRUNCATE` grant.

**SQLite (local mode only)** has no RLS. There the application filter is the only barrier. Cross-tenant tests run on
both databases; the RLS tests run on PostgreSQL only. `docs/acceptance.md` will say so.

### 5. The data plane: application keys and asserted principals
*Implemented by ADR-0051 (keys, `assertPrincipal`, confirmations bound to credential and end user) and ADR-0052
(conversations bound to their owner, *Ask as* recorded).*

- **Application keys.** `POST /api/v1/stacks/{id}/app-keys` (operator) creates a key. It is scoped to one stack and,
  optionally, one release.
  - The key is shown once.
  - It is stored as a SHA-256 hash with a prefix for lookup.
  - It can be revoked, has an optional expiry and records when it was last used.
  - `/runtime/v1/apps/{id}/invoke` requires `Authorization: Bearer <app key>` in `oidc` mode.
- **The end user.** Who the end user is, is the calling application's claim. A key has `assertPrincipal: false` by
  default:
  - With `false`, every call is the anonymous principal. It reads only documents shared with everyone (`*`), and its
    sessions and confirmations are bound to that key.
  - With `true`, only for a server-side caller the operator trusts (a backend, a channel adapter, BACKLOG M5-1), the
    caller may send `X-Iakare-Principal`. The run records `principalAssertedBy: <key id>`.
  - This is explicit impersonation by a named credential, not an implicit one.
  - Verifying an end-user token from the application's own identity provider is later work. It is noted, not decided
    here.
- **The studio's *Ask as*** (Run panel, golden set, evaluations with `principal`) stays: testing ACLs needs it.
  - It requires editor.
  - The run and the audit record `impersonating:<principal>` and the studio user.
  - It goes through `/api/v1`, never through the application key route.
- **Confirmations (M3-6).** A pending write action records the principal and the credential that started it: the
  studio user, or the app key with its asserted principal. Only the same pair can confirm it. A session id alone no
  longer approves.

### 6. Phases
Each phase is its own PR with its migration (reversible), tests and docs:

| Phase | Content | Done when |
|---|---|---|
| A1 | `tenants`, `tenant_id` on the six tables (backfill), `iakare_app` role, `dbadmin setup` and `doctor`, RLS policies, tenant per transaction (API, worker, scorer), worker scope | Cross-tenant tests through the API on both databases; on PostgreSQL, direct SQL as `iakare_app` with the other tenant set reads and writes nothing; unique-constraint test |
| A2 | `users`, `memberships`, `Principal`, `require()` on every route, OIDC bearer verification, CLI grant, audit actor and `via` | Route-table test; permission matrix role × route; token cases: no token, bad signature, `alg: none`, HS256 with the public key, wrong issuer or audience, expired, unknown `kid`, revoked membership; local mode refuses a non-loopback client |
| A3 | Application keys, `assertPrincipal`, *Ask as* recorded, confirmations bound to principal and credential | Replay and escalation tests: another key, another principal, a revoked or expired key, a viewer trying *Ask as* |
| A4 | Browser login (authorization code with PKCE) and the web's user menu and members screen | Separate ADR. It chooses between tokens in the browser and an API-side session cookie, after reading the current OAuth guidance for browser-based apps |
| A5 | A live run against a real identity provider, recorded in PROGRESS | Evidence, not fixtures |

## Alternatives considered
- **Application filtering only.** This is what exists today. One missed `where` leaks data, and spec 08 asks for RLS
  where feasible.
- **One database or schema per tenant.** Stronger isolation, but migrations, pooling and the worker multiply per
  tenant. Possible later for a dedicated deployment; not needed for a shared one.
- **Roles from token claims (groups).** Less to administer, but the IdP's configuration would decide permissions in
  this product, and a group rename could grant admin. A claim-to-role mapping can be added later as an explicit,
  audited setting.
- **Authlib or joserfc instead of PyJWT.** PyJWT is already installed (through `mcp`) and covers JWKS with caching and
  the claim checks needed. Adding a JOSE library would bring a second one for the same job.
- **Keeping `X-Iakare-Principal` trusted in `oidc` mode.** Rejected: any caller could read any private document.

## Consequences
- Local mode, CLI and tests keep working without an identity provider. Only `oidc` mode adds configuration.
- Every route gains a permission declaration, and every session gains a tenant. A query without a tenant fails
  closed: no rows on PostgreSQL, an error in the tenant-context guard on SQLite.
- The worker and scorer become tenant-aware. A job that names no tenant cannot run.
- Deployments need two database roles. A single-role setup still works because of `FORCE`; `dbadmin doctor` flags
  it.
- Until phase A4, a shared installation is usable through the CLI and API with tokens, and the studio only in local
  mode. The README will say so.

## Not in this ADR
- SCIM or user provisioning from the IdP.
- Multi-tenant self-service sign-up.
- An end-user token from the application's own IdP for the data plane.
- Per-document ACL editing by role. Documents keep their own ACL (spec 11).
- Secrets per project. They stay per tenant, admin only.

## Update 2026-12-11: phase A2 implemented
What was built, and where the implementation settled a point the decision above left open.

- **Permissions.** Eight, in `iakare_api/auth.py`. A test lists every route with its permission and fails on a route
  without one, or with another.

  | Permission | Granted by | Routes |
  |---|---|---|
  | `tenant:read` | any role, in any project | registry, local models, project list (only projects with a role), validation results, HITL queue (only projects the caller edits) |
  | `tenant:design` | editor or admin, in any project | wizard, validation, connection checks, secret names, new and imported designs (plus editor in the target project) |
  | `project:create` | editor or admin of every project | new project |
  | `secrets:manage` | admin of every project | store and delete secrets |
  | `stack:read` | any role in the project | designs, versions, export, documents list, runs, dashboard, datasets, evaluations, release, plans |
  | `stack:edit` | editor or admin in the project | draft and versions, documents, datasets, golden set, evaluation runs, source check |
  | `stack:run` | editor or admin in the project | `/runtime/v1` (until A3's application keys) |
  | `deploy` | operator or admin in the project | create, approve and apply plans, verify |
- **The grant command** is `python -m iakare_api.dbadmin grant --issuer … --sub … --role … [--project …]`, with
  `revoke` and `members`, not `iakare admin grant`. The `iakare` CLI has no database access; this is the same reason
  `doctor` lives there. Grants are audited with the actor `dbadmin`.
- **Tenant of a request.** A user with roles in one tenant works there. With roles in several tenants, the request
  names one in `X-Iakare-Tenant`; without it the API answers 400. With no role anywhere, it answers 403. The user row
  is created on the first valid token and carries no role.
- **`via`.** `local`, `token`, `cli` (the grant command) and `system` (worker, scorer).
  - A bearer token does not tell the studio from the CLI. A client could declare which one it is, but nothing could
    check that claim, so it is not recorded.
  - `app-key:` and `impersonating:` come with A3.
- **The end user (`X-Iakare-Principal`).**
  - Local mode is unchanged.
  - In OIDC mode the default is the signed-in user's id. Another value is *Ask as*: it is accepted only from an editor
    of the project, and is not yet recorded as impersonation (A3).
- **Deployment actors.** Who created, approved or applied a plan is now the authenticated user. Before A2 it was the
  `X-Iakare-Principal` header, in local mode too, so any caller could name the approver. `IAKARE_REQUIRE_SECOND_APPROVER`
  is implemented.
- **Database.**
  - `users` has no tenant and no row-level security, since one person can belong to several tenants.
  - `memberships` has the tenant policy, plus a read-only policy for a new `auth` scope. A request reads its user's
    memberships in that scope before it knows its tenant. A test runs this as the application role and checks that
    the scope cannot insert a membership.
- **Issuer outages.**
  - Discovery runs at startup; if it fails, the API does not start.
  - A JWKS fetch that fails later answers 503, not 401, so a client keeps a good token.
  - Every refused token is logged with its reason, never with the token itself.
- **Compose.** The default network has a fixed range (`IAKARE_COMPOSE_SUBNET`, default `172.31.250.0/24`), which the
  API trusts in local mode. The web container's proxy and Docker's gateway for the published port are in that range.
  - Every container on that network can reach the API.
  - Nothing outside it can.
- **The CLI.** `iakare eval` and `iakare gate` send `IAKARE_API_TOKEN` as a bearer token, over https or to this
  machine only, and `IAKARE_API_TENANT` as the tenant.
- **Left for A4.** An HTTP API and screen for members. Until then, the studio works in local mode only.
