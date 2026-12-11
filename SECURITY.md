# Security policy

Iakare Forge is pre-alpha. Local mode, the default, has **no login**: the API accepts loopback clients (and the Compose
network) only. A shared installation uses OIDC mode: bearer tokens, roles per project and PostgreSQL row-level security
(ADR-0032). The studio has no browser login yet, and the data plane takes an editor's token until application keys
(BACKLOG M5-A3, M5-A4).

Report vulnerabilities privately through GitHub: **Security → Report a vulnerability** on this repository (do not open a
public issue). Include steps to reproduce and impact.

Implemented controls (M1): no inline secrets (rejected at API boundary, `secret://` references only), safe YAML parsing,
request size limits, RFC 9457 errors without payload echo, metadata-only request logs, tenant scoping on every query,
security headers, non-root containers with read-only filesystems, localhost-only port bindings, pinned dependencies,
secret scanning and dependency audits in CI. See `docs/spec/08-security-testing.md` for the full threat model and roadmap.
