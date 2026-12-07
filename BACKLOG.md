# Backlog

Ordered by milestone (see `docs/spec/07-roadmap.md`). Priority: P0 blocks the milestone, P1 needed for the milestone, P2 nice to have.
Every item needs tests, docs and evidence before it is marked done (AGENTS.md Definition of Done).

## M1 leftovers / debt
| ID | Item | Priority | Depends on | Acceptance |
|---|---|---|---|---|
| M1-D1 | Generate TS IR types from `packages/schemas` (or OpenAPI) instead of hand-written `types.ts` | P1 | — | CI fails on drift |
| M1-D2 | Edit subgraph public ports and parameter bindings in the UI (today: view only; editable via YAML) | P1 | — | Add/remove/remap a public port; validator agrees |
| M1-D3 | Inline group expansion (show internal nodes in place) in addition to drill-down | P2 | — | Expand/collapse keeps semantic hash |
| M1-D4 | Revision history panel with semantic diff between revisions | P1 | — | Diff lists node/edge/config changes |
| M1-D5 | Playwright E2E smoke (create → edit → validate → save → export → import) | P0 for M2 | — | Runs in CI against Compose |
| M1-D6 | Idempotency-Key support on mutating endpoints | P1 | — | Replayed POST returns the same result |
| M1-D7 | Canvas performance baseline at 100/500 nodes (spec 08) | P1 | M1-D5 | Measured numbers recorded with hardware |
| M1-D8 | Accessible list mode for the graph (spec 02) | P2 | — | Keyboard-only edit of nodes/edges |
| M1-D9 | Upgrade @xyflow/react 12 → 13 | P2 | — | All canvas behaviour unchanged |
| M1-D10 | Autosave conflict UX: show diff between local and server draft | P2 | M1-D4 | |
| M1-D11 | Template upgrade (re-apply newer template version to an instance with diff) | P2 | M1-D4 | |

## M2 — Runtime, model gateway, RAG
| ID | Item | Priority | Acceptance |
|---|---|---|---|
| M2-1 | Secret backend (envelope encryption with key outside DB) + `credential_refs` table, masked display, test connection | P0 | No secret ever returned to browser; rotation |
| M2-2 | Model adapter contract tests (401/403/429/timeout/malformed) + Gemini, OpenAI, Anthropic, OpenAI-compatible adapters (verify SDK/LiteLLM versions first) | P0 | Live probe opt-in; fixtures labelled |
| M2-3 | SSRF guard for custom endpoints (scheme/host/port, DNS + resolved IP, no metadata/link-local, redirect checks) | P0 | Security test matrix from spec 08 |
| M2-4 | Worker + Redis + transactional outbox (ADR needed) | P0 | Idempotent consumers, bounded retries |
| M2-5 | Ingestion: upload (quarantine, MIME sniffing, size/page limits), PDF/TXT parser, recursive chunker, embeddings, Qdrant, index versions | P0 | Real corpus indexed; publish after completion |
| M2-6 | Dense retrieval with ACL filter + citations | P0 | ACL test denies other user's docs |
| M2-7 | Runtime `/runtime/v1/apps/{id}/invoke` with ExecutionContext (deadline, budget, cancellation) | P0 | Release isolation |
| M2-8 | Mark adapters `implemented` only after contract tests; registry `REGISTERED_ADAPTERS` | P0 | Status visible in palette |

## M3 — MCP, agent, wizard, harness
MCP Streamable HTTP via official SDK (pinned), demo read-only MCP server, allowlist + deny writes, bounded agent loop,
session memory, guardrails, wizard (Gemini default; OpenAI/Anthropic/custom selectable; structured JSON output validated
by the harness; one repair attempt; deterministic template fallback), capacity/cost estimators with explicit unknowns.

## M4 — Telemetry, evaluation, compiler
OTLP ingestion + normalization, Langfuse adapter, datasets (versioned), deterministic metrics, Ragas/DeepEval subset,
policy engine + CI gate CLI (exit 0/1/2, JUnit), compiler → DeploymentPlan with plan hash, approvals bound to hash,
local apply/verify. Demo of `docs/spec/18-acceptance-demo.md` end to end.

## M5+
Auth (OIDC) + RBAC + PostgreSQL RLS, tenant isolation tests at DB level, load tests, Datadog export, OpenTofu (M6), marketplace (M7).
