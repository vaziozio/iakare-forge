# ADR-0053: A production package for the client's infrastructure

- Status: accepted
- Date: 2026-12-15
- Builds on: ADR-0032 (authentication and row-level security), ADR-0042 (worker lanes), ADR-0051 (application keys)

## Context
`infra/compose/docker-compose.yml` is for one person on one machine:
- local mode, with no login;
- ports on loopback;
- the demo MCP server;
- the API migrating at startup with the database owner's credentials.

Installing in a client's network needs more than a set of flags on that file:
- sign-in;
- a database and a vector store the client already runs;
- TLS;
- a process that does not hold more privilege than it uses;
- a way to tell, before anyone uses it, that the configuration is safe.

A hosted (SaaS) installation needs all of this too, plus its own layers on top.

## Decision
**`infra/production`.** A compose file and three overlays, built from this repository's Dockerfiles.

- **`compose.yml`:**
  - `migrate` is a job, the only service with the owner's credentials. It runs `dbadmin setup` and exits.
  - `api` and `worker` start after the job succeeds and connect as the application role.
    - `IAKARE_ENVIRONMENT=production`, OIDC, the demo MCP server off.
    - `sslmode=require` to the database by default.
    - The API runs no jobs (`IAKARE_WORKER_ENABLED=false`); the worker process does (ADR-0042).
  - `web` serves the studio and proxies the API. It is the only published service, on loopback by default, for the
    client's load balancer.
  - Every service is read-only, drops all capabilities, has `no-new-privileges` and rotates its logs.
  - The connection URLs are built from their parts, so the application role's password is given once.
- **`compose.tls.yml`:** TLS terminated in `web` with the client's certificate.
  - TLS 1.2 and 1.3, HSTS.
  - Port 80 only redirects.
  - The site configuration is shared with plain HTTP (`infra/compose/nginx-site.conf`), so both serve the same routes
    and headers.
- **`compose.bundled.yml`:** PostgreSQL and Qdrant on the host, not published, for an installation without managed
  ones.
- **`compose.ca.yml`:** a CA bundle (`SSL_CERT_FILE`) for an identity provider or endpoint signed by a private CA. It
  replaces the trust store, intentionally and visibly (spec 08: "custom CA only intentional").
- **Images:** `<prefix>/api:<version>` and `<prefix>/web:<version>` with OCI labels. They are built locally, or built
  once and pushed to the client's registry. This project publishes no images (nothing is published without
  authorization).

**Preflight.** `iakare_api/preflight.py` checks the settings of a production installation.
- The API runs it at startup and does not start on an error. `python -m iakare_api.preflight` prints the findings.
- Errors:
  - local mode;
  - an issuer that is not https, or no audience;
  - a database other than PostgreSQL, or the API connecting as the owner;
  - no master key, or an invalid one;
  - a CORS origin that is not https, or is loopback;
  - an unknown `IAKARE_ENVIRONMENT` (a typo such as `prodution` would otherwise skip every check).
- Warnings:
  - the API holding the owner's credentials;
  - Qdrant outside the network without a key;
  - `DEBUG` logs;
  - the demo MCP server.
- Findings name settings, never values.

**Checks.**
- Unit tests read the package's files and hold its invariants:
  - hardening;
  - owner credentials only in `migrate`;
  - only `web` published;
  - pinned images;
  - every required variable in `env.example`;
  - TLS with HSTS.
- CI validates the compose files with every overlay.
- The whole package was run against a test identity provider with a private CA; results are in the runbook.

## Consequences
- An installation either starts safe or does not start, and says which setting to fix.
- Compromising the API does not give the owner's credentials. The API cannot alter the schema or bypass row-level
  security.
- **Gaps, stated in the runbook:**
  - The studio has no browser login (M5-A4), so in production it cannot call the API yet. Applications (application
    keys) and API clients with tokens can.
  - Several API replicas need a shared rate limiter for application keys.
  - No Helm chart or infrastructure as code yet (M6).
