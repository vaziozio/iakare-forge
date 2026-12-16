# Installing Iakare Forge on your infrastructure

This runbook installs the production package in `infra/production` (ADR-0053) on one host with Docker Compose.

The package contains:
- the images (`api`, `web`), built from this repository;
- a compose file and three overlays;
- a preflight that refuses an unsafe configuration.

It is also the base of a hosted (SaaS) installation, which adds its own layers on top: tenant sign-up, billing, and
operations at scale.

People sign in to the studio with your identity provider (ADR-0054).
- Your applications use application keys on `/runtime/v1` (ADR-0051).
- The `iakare` CLI and other API clients use an access token from your identity provider.
- Grant the first administrator on the server (below); after that, admins use the studio's *Members* screen.

## What you need

| | |
|---|---|
| A Linux host | Docker Engine with Compose v2.24+ (`!override` in `compose.tls.yml`). Size it by measuring your own load; this project publishes no capacity figures. |
| PostgreSQL 15+ | An owner that migrates, and a database. Managed (RDS, Cloud SQL, Azure) or yours. Or `compose.bundled.yml`. |
| Qdrant | v1.20 or later, reachable from the host. With an API key if it is outside the host. Or `compose.bundled.yml`. |
| An OIDC identity provider | An https issuer with a discovery document, RS256/ES256 tokens, and an audience for this API (Keycloak, Entra ID, Okta, Auth0, Google…). For the studio, a **confidential client** (authorization code, PKCE S256). Redirect URI `https://<IAKARE_PUBLIC_HOST>/auth/callback`; post-logout redirect URI `https://<IAKARE_PUBLIC_HOST>/`. Its id and secret go in `IAKARE_OIDC_CLIENT_ID` and `IAKARE_OIDC_CLIENT_SECRET`. |
| A DNS name | `IAKARE_PUBLIC_HOST`, with a TLS certificate: yours (`compose.tls.yml`) or your load balancer's. |
| Model providers | Keys entered later in the studio or through the API (stored encrypted), or your own OpenAI-compatible server (`IAKARE_LOCAL_MODEL_URL`). |

## Install

1. **Configuration.**
   - Copy `infra/production/env.example` to `infra/production/.env`, then `chmod 600 infra/production/.env`.
   - Fill in every value. The comments explain each one.
   - Passwords go into connection URLs: use letters and digits, or URL-encode them.
   - Generate the secret-store master key once and **keep a copy outside the host**. Losing it makes every stored
     credential unreadable.

2. **Choose the overlays** (`-f` options, in this order):

   | File | When |
   |---|---|
   | `compose.yml` | Always. Web listens on plain HTTP for your load balancer. |
   | `compose.tls.yml` | TLS terminated here, with `tls.crt` (full chain) and `tls.key` in `IAKARE_TLS_DIR`. Port 80 only redirects. |
   | `compose.bundled.yml` | PostgreSQL and Qdrant on this host (volumes `pgdata`, `qdrant_data`). |
   | `compose.ca.yml` | Your identity provider or a model endpoint uses a private CA. |

   With `compose.ca.yml`, `IAKARE_CA_BUNDLE` replaces the trust store. It must hold the public roots as well as your
   CA. Python 3.13 checks certificates strictly: a CA without *Authority Key Identifier* and *Subject Key Identifier*
   extensions is refused ("Missing Authority Key Identifier").

3. **Build and start.**

   ```bash
   cd infra/production
   F="-f compose.yml -f compose.tls.yml"          # plus the overlays you chose
   docker compose --env-file .env $F up -d --build --wait
   ```

   Startup runs in this order:
   1. `migrate` migrates the database as the owner, creates or updates the application role, and exits.
   2. `api` and `worker` start as the application role, which row-level security applies to (ADR-0032). The API
      reads your issuer's discovery document and refuses to start without it.

   To build once and push to your registry, set `IAKARE_IMAGE_PREFIX` to your registry and run
   `docker compose --env-file .env $F build && docker compose --env-file .env $F push`. Other hosts then only `pull`.

4. **First administrator.** Nobody has a role until you grant one on the server. No token claim grants a role.

   ```bash
   docker compose --env-file .env $F exec api python -m iakare_api.dbadmin grant \
       --issuer "$IAKARE_OIDC_ISSUER" --sub <subject of the person> --role admin
   ```

   Roles: viewer, editor, operator, admin. Add `--project <id>` to limit a role to one project. Use `members` to list
   grants and `revoke` to remove one.

   After that, an admin of every project gives and removes roles in the studio: *Members* in the account bar
   (ADR-0055). A person signs in once, sees "no role yet", and then appears there.

## Check it

```bash
docker compose --env-file .env $F ps                                         # all healthy, migrate exited 0
docker compose --env-file .env $F exec api python -m iakare_api.preflight    # "ok": true
docker compose --env-file .env $F exec api python -m iakare_api.dbadmin doctor   # row-level security applies
curl -fsS https://$IAKARE_PUBLIC_HOST/health/ready
curl -s -o /dev/null -w "%{http_code}\n" https://$IAKARE_PUBLIC_HOST/api/v1/projects              # 401
curl -s -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer $TOKEN" https://$IAKARE_PUBLIC_HOST/api/v1/projects  # 200 with a role
```

The package was checked this way on 2026-12-15:
- all overlays together;
- a test identity provider with a private CA;
- a self-signed certificate.

Browser sign-in was checked the same way on the same day, with headless Chromium. In order:
1. A person without a session saw *Sign in*.
2. The provider got S256 and the exact redirect URI.
3. Back in the studio, the bar showed the person and "admin in every project".
4. The session cookie was HttpOnly, Secure, SameSite=Strict and invisible to page scripts.
5. A request without `X-Iakare-Client` got 403. With it, 200; creating a project, 201.
6. A blank canvas opened, and the design was created through the session.
7. After *Sign out*, the provider's logout led back to *Sign in*, and the API answered 401.
8. A person with no role saw "no role yet".

Results:

| Check | Result |
|---|---|
| Plain HTTP | 301 to https |
| HSTS | sent |
| No token | 401 |
| Token signed with another key | 401 |
| Token without a role | 403 |
| After the grant | 200 |
| A credential stored with the master key | 204 |
| `doctor` | ok, as `iakare_app` |
| `preflight` | ok |
| Owner credentials in api, worker and web | none |
| Published ports | only web's |
| A second `up` (upgrade) | migrate ran again, nothing broke |

## What the preflight refuses

The API runs it at startup when `IAKARE_ENVIRONMENT=production`. Findings name the setting, never its value.

| Error (the API does not start) | Warning (logged) |
|---|---|
| auth mode other than `oidc`; issuer not https; no audience | the API holds the owner's credentials |
| database other than PostgreSQL, or the API connecting as the owner | Qdrant outside the network without an API key |
| no master key, or one that is not a Fernet key | `DEBUG` logs |
| a CORS origin that is not https or is loopback | the demo MCP server configured |
| `IAKARE_ENVIRONMENT` other than `development` or `production` (a typo would skip every check) | |

## Operate

- **Logs.**
  - Use `docker compose logs api worker web`; each file is rotated at 20 MB, 5 files kept.
  - Logs carry ids, statuses and timings, never questions, answers or keys.
- **Traces.** `IAKARE_OTEL_ENDPOINT` sends run traces to your collector (docs/telemetry.md).
- **Backups.**
  - PostgreSQL holds designs, documents' metadata, runs, evaluations, audit and encrypted credentials. Back it up
    with `pg_dump` or your provider's snapshots.
  - Qdrant holds the document vectors. Snapshot it through its API (`POST /collections/{name}/snapshots`) or back up
    its volume.
  - Keep the master key with the backups, but not in the same place.
- **Upgrade.**
  1. Back up the database.
  2. Check out the new version and set `IAKARE_VERSION`.
  3. Run `up -d --build --wait` again. `migrate` applies the new migrations before the API starts.
  4. Every migration is reversible. To roll back, first downgrade the schema with the **new** images, which hold the
     downgrade steps: run `docker compose --env-file .env $F run --rm migrate alembic -c alembic.ini downgrade -1`,
     once per migration added. Then go back to the previous version and run `up -d --build --wait`.
- **Rotate the master key.**
  1. Put the new key first: `IAKARE_SECRETS_MASTER_KEY=<new>,<old>`.
  2. Restart `api` and `worker`.
  3. Remove the old key only once every credential has been stored again.
- **Rotate the database passwords.**
  - The application role: change `IAKARE_DB_APP_PASSWORD` and run `up -d`. `migrate` sets the new password on the role
    before the API restarts with it.
  - The owner: change it in PostgreSQL first, then in `.env`.
- **Renew the TLS certificate.** Replace the files in `IAKARE_TLS_DIR`, then
  `docker compose --env-file .env $F restart web`.
- **Scale.** Run more workers by adding services with `--lanes` (ADR-0042). Several API replicas share the
  application keys' rate limit through the database (ADR-0057); keep their clocks synchronised (NTP).
