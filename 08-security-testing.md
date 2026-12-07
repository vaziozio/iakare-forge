# 08 — Segurança, testes e operação

## Threat model
Assets: provider keys, private datasets, trace payloads, infrastructure credentials, evaluation policies, approvals, tenant identity. Trust boundaries: browser/API, worker/model provider, control/data plane, custom endpoint, connector/backend, imported YAML/files, deployment executor. Risks: credential leakage, SSRF/DNS rebinding, cross-tenant reads, malicious prompts and manifest, arbitrary command execution, unbounded spend, replay, supply-chain compromise, unsafe cloud mutation.

## Controls
- OIDC in shared environments, RBAC viewer/editor/operator/admin with deployment approval permission separate from editing. Local dev mode explicitly bound to localhost; no anonymous remote deployment. Tenant/project authorization every query and job; PostgreSQL RLS where feasible, cross-tenant integration tests. Audit actor, scope, hash, operation and result; never log secrets.
- Encrypt secrets at rest using managed KMS/envelope or local key outside DB; TLS; masked identifiers; no secret return to browser. Rotate, revoke, short-lived deploy credentials. Exclude secrets from source, LLM prompts, exports, telemetry and errors.
- SSRF: validate URL scheme/host/port, DNS and resolved IP, disallow link-local/cloud metadata and redirects to blocked destinations; restrict egress network policy, revalidate on connection. Private endpoints allowed only in self-hosted environment or explicitly configured customer-side connector; explicit host allowlist, no generic HTTP proxy. TLS verification default, custom CA only intentional; no insecure toggle in hosted mode.
- Upload: MIME/signature checks, size/page/row limits, quarantine, safe parsing with time/memory limits, no macros/execution, zip bomb protection if archives supported. Treat text as data, not instructions. User consents to model egress and sees destination. Data minimization and redaction before external calls; PII detector not guarantee. LGPD/GDPR retention/deletion controls and processing inventory; do not claim compliance certification.
- LLM output schema validation, allowlisted component refs, patch restrictions, no shell tools, max retries/tokens; external judge content untrusted. No user-uploaded executable plugins in MVP. Reviewed template compiler, no command interpolation, subprocess argument arrays, isolated low-privilege executor, no Docker socket exposure in API. Signed approvals tied to exact plan hash, actor, env, expiration; idempotency and replay prevention.
- Quotas, request size limits, queue caps, rate limiting, max eval cost, cancel, budget reconciliation; alerts on failures. External telemetry optional and opt-in.
- Pin dependencies, SBOM, secret scanning, dependency audits, container non-root, minimal images, secure headers/CORS/CSRF appropriate to auth, dependency license review. Responsible disclosure in SECURITY.md.

## Test matrix
Unit: IR parse/hash/migrations, graph compatibility, costs and unknowns, sampling/dedup, metric formula, policy outcomes, compiler diff, redaction.
Contract: every adapter with recorded sanitized fixtures; 401/403/429/500/timeout, pagination, unsupported capability, malformed response; opt-in live smoke with separate secrets. Never send production traces in tests.
Integration: Postgres/Redis/worker, ingest→score→policy, retry, cancellation, quota, revision concurrency, approval invalidation, partial apply, export/import, data deletion.
E2E Playwright: wizard→candidate→canvas→edit→validate→plan→approval→verify; manual setup; offline evaluation; real connector tests optional; fixture mode identified.
Security: cross-tenant IDs/jobs/downloads, SSRF IPv4/IPv6/DNS/redirect, malicious file prompt, YAML unsafe tags, credential redaction, shell injection, stale approval, replay and privilege escalation.
Performance: canvas 100/500 nodes with responsiveness baseline; ingestion tests 10/50/100 spans/s and realistic payloads, measure queue lag/drop/CPU/memory; no SLA claims without load evidence. Offline run scaling, rate limits and cancellation. Use k6/Locust with synthetic app.

## CI gates
ruff/format + mypy or pyright; pytest; ESLint/tsc/Vitest; Playwright smoke; build Docker; migration check; secret scan (gitleaks or equivalent); dependency scan; report coverage (target core >=85%, not substitute for test quality). CI fixtures default deterministic, live calls manual workflow and cost cap. Gate on critical failure; document accepted risks.

## Operational runbooks
Provider outage: pause affected jobs, circuit breaker, keep ingestion bounded, replay idempotently after recovery. Budget exhausted: stop paid eval, preserve trace metadata and mark missing score, notify owner. Partial deploy: inspect operation log, compare state, propose compensation, require approval. Data exposure: revoke credentials, stop egress, preserve redacted audit, assess affected tenants and notify per policy. DB restore: encrypted backup, restore test, documented RPO/RTO measured rather than promised. Expose /health/live and /health/ready, worker heartbeat, queue and error metrics.


## RAG, MCP e runtime
Aplicar ACL no index e no runtime, propagar identidade de usuário sem impersonação implícita, filtrar resultados antes de enviar ao modelo. Testar cross-tenant e ACL revocation. Tratar documentos, tool outputs e descrições MCP como conteúdo não confiável. Allowlist de hosts e egress, DNS revalidation e bloqueio de metadata endpoints; acesso privado permitido somente via policy explícita. Isolar parser, limitar tamanho, páginas, descompressão e tempo. MCP writes deny-by-default; aprovação vinculada a tool, argumentos canonizados, identidade e prazo; não repetir ação não idempotente em timeout ambíguo. Testar tool poisoning, schema drift, oversized output, prompt injection, credential leakage e runaway loops. Logs não incluem documentos nem argumentos sensíveis por padrão. Runtime deployment e tool invocation têm autorizações distintas.
