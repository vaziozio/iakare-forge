# Architecture Decision Records
| ADR | Title |
|---|---|
| [0001](0001-modular-monolith.md) | Modular monolith with a pure core package |
| [0002](0002-ir-v2-canonical-hash.md) | IR v2alpha1 canonical form and semantic hash |
| [0003](0003-persistence-and-licences.md) | Persistence and dependency licences |
| [0004](0004-subgraph-representation.md) | Subgraph instances carry their internal graph |
| [0005](0005-component-status-and-registry.md) | Registry manifests as data, status gating |
| [0006](0006-frontend-editor-state.md) | Frontend editor state, history and autosave |
| [0007](0007-deterministic-wizard.md) | Deterministic wizard before the LLM planner |
| [0008](0008-rename-iakare-forge.md) | Rename to Iakare Forge, keep legacy documents readable |
| [0009](0009-m2-runtime-slice.md) | M2 vertical slice and the runtime package |
| [0010](0010-secret-backend.md) | Local secret backend with envelope encryption |
| [0011](0011-job-queue-without-redis.md) | Database job queue instead of Redis for M2 |
| [0012](0012-mcp-toolkit-and-agent-loop.md) | MCP toolkit and the bounded agent loop (M3) |
| [0013](0013-deterministic-guardrails.md) | Deterministic guardrails on the request path (M3) |
| [0014](0014-llm-assisted-wizard.md) | LLM-assisted wizard: the planner interprets, the rules compose (M3) |
| [0015](0015-planner-adjustments.md) | Planner adjustments: tailor a template within checked limits, never author one (M3) |
| [0016](0016-planner-consensus-cache-limits.md) | Planner consensus over samples, in-memory cache, single-flight and limits (M3) |
| [0017](0017-confirmed-writes-and-session-state.md) | Write tools with confirmation, bound arguments and session state (M3) |
| [0018](0018-offline-agent-evaluation.md) | Offline evaluation of agents with tools and actions (M4-5..M4-9) |
| [0019](0019-opentelemetry-run-traces.md) | Run traces exported as OpenTelemetry (M4-3) |
| [0020](0020-run-content-in-traces-by-design.md) | Run content in traces, decided by the design (M4-10, proposed) |
| [0021](0021-judged-and-online-evaluation.md) | Judged metrics and online evaluation (M4-1) |
| [0022](0022-estimated-cost-from-dated-prices.md) | Estimated cost from a dated price table (M4-1) |
| [0023](0023-judge-fallback-to-the-answering-model.md) | The answering model judges only when no judge is set (M4-1) |
| [0024](0024-agent-reply-language.md) | The agent's reply language, and fixed replies in it |
| [0025](0025-judge-sees-the-previous-turn-and-why-a-rubric-failed.md) | The judge sees the previous turn and what the agent did; a failed rubric says why |
| [0026](0026-cost-budgets-enforced.md) | Cost budgets are enforced from the dated price table (M4) |
| [0027](0027-runs-view-and-dashboard.md) | A Runs view with a dashboard and a run table (M4) |
| [0028](0028-deployment-plan-approval-and-local-release.md) | Deployment plan, approval bound to its hash, and a local release (M4) |
| [0029](0029-label-based-retrieval-metrics.md) | Label-based retrieval metrics (recall@k, MRR, nDCG@k) and exact match (M4) |
| [0030](0030-golden-set-generation-review-and-files.md) | Golden set: generated from passages, labels by construction, reviewed before trust (M4-2) |
| [0031](0031-wizard-files-local-profile-and-chunking.md) | Wizard files: a local profile, a rule-based chunking suggestion, content only through the description (M3-8, M3-13) |
| [0032](0032-authentication-rbac-and-row-level-security.md) | Authentication (OIDC), project roles, application keys and PostgreSQL row-level security (accepted; A1–A4 implemented, A5 open) |
| [0033](0033-parser-services-over-http.md) | Parser services over HTTP (`parser.http`, contract parse@1) and planned chunking strategies (M4) |
| [0034](0034-hitl-actions-screen.md) | HITL actions: one screen for work that waits on a person, golden-set review first (M4) |
| [0035](0035-revision-history-and-semantic-diff.md) | Revision history and a semantic diff between versions, matched by id, consistent with the semantic hash (M1-D4) |
| [0036](0036-inactive-projects.md) | Inactive projects: hidden from lists and the review queue, never deleted, reversible |
| [0037](0037-faithfulness-on-what-the-model-wrote.md) | Faithfulness on what the model wrote: platform texts skipped offline, `judge-v3`, `piiAllow` for public contacts |
| [0038](0038-hybrid-retrieval-reranking-mmr.md) | Hybrid retrieval (dense + BM25 sparse, RRF in Qdrant), `reranker.tei` cross-encoder, MMR; old indexes ask for a reindex |
| [0039](0039-model-fallback.md) | Model fallback on the bounded agent: ordered list, timeout/429/5xx, within deadline and budget, `raw` never crosses providers |
| [0040](0040-langfuse-export-and-scores.md) | Langfuse exporter: observation types, cost, session pseudonym, opt-in redacted content, scores via the Scores API; local instance |
| [0041](0041-long-term-customer-memory.md) | Long-term memory per customer: proposed by the agent, stored after the customer confirms, no identifiers, TTL, access and erasure (LGPD) |
| [0042](0042-volume-worker-lanes-and-runs-rollups.md) | Volume: worker lanes and a separate worker process, concurrent collection creation, pre-aggregated Runs view, generated volume set |
| [0043](0043-long-term-memory-pii-policy-and-sealed-facts.md) | Long-term memory: the design decides which identifiers a fact may hold (`allowedPii`), facts sealed at rest, `maxFacts` without a platform default |
| [0044](0044-design-owned-injection-checks.md) | Input guardrail owned by the design: its own injection phrases (plain text), optional check of retrieved passages and tool results (flag or drop); `guardrailSignals` and `notProposed` checks |
| [0045](0045-monthly-cost-budgets.md) | Monthly cost budgets per tenant, project and design: nested limits, block (429, fail closed without a price) or alert, threshold and forecast alerts, cost drivers and rule-based opportunities |
| [0046](0046-release-policy-gates-the-release.md) | A project's release policy gates the release: the plan carries the version's latest qualifying evaluation (reviewed golden set, every case), gated again with the admins' checks; blocker otherwise, override by a project admin with a reason |
| [0047](0047-runtime-app-catalog.md) | The runtime lists released apps for channels (`GET /runtime/v1/apps`), with the session values each needs, read from the released version |
| [0048](0048-project-quality-and-inactive-golden-sets.md) | A project's Quality screen: golden sets with every version, evaluations with every case, each release's evidence; a golden-set version is set aside (inactive) by a project admin, never deleted |
| [0049](0049-who-reviewed-each-golden-set-case.md) | The server records who reviewed each golden-set case and when (never taken from a file), kept while the case is unchanged; not part of the dataset hash |
| [0050](0050-keep-evaluation-answers-opt-in.md) | A project can keep the answers of its evaluation turns: opt-in, frozen per run, PII redacted, sealed, expiring, editors only, every read audited; never real requests or tool arguments |
| [0051](0051-application-keys.md) | Application keys for `/runtime/v1`: one app, shown once, SHA-256 at rest, revocable, rate per key; anonymous unless the key may name the end user; confirmations bound to credential and end user |
| [0052](0052-conversation-owner-and-ask-as.md) | A conversation (memory, values, pending actions) belongs to `<credential>|<end user>`; *Ask as* recorded on the run and in the audit log |
| [0053](0053-production-package.md) | Production package for the client's infrastructure: migrate job with the owner's credentials, OIDC API and worker as the application role, TLS, external or bundled PostgreSQL and Qdrant, preflight that refuses an unsafe configuration |
| [0054](0054-studio-browser-sign-in.md) | Studio sign-in in the browser: the API as Backend-for-Frontend (RFC 10017), code flow with PKCE, server-side session in an HttpOnly SameSite=Strict cookie, CSRF header, no provider token kept |
| [0055](0055-members-screen.md) | Members screen: admins of every project grant and remove roles in the studio, only to people who signed in once; last admin kept; audited |
| [0056](0056-tenant-switch.md) | Tenant switch in the studio: each request names its tenant (checked against memberships), the choice remembered per person; clear message for an empty tenant |
| [0057](0057-shared-rate-limit.md) | Application-key rate limit shared by every API replica: a counter per key and minute in the database, sliding-window estimate, refused requests not counted |
| [0058](0058-connect-to-the-checked-address.md) | User-supplied endpoints connect only to an address the SSRF guard checked (closes DNS rebinding); host name kept for `Host` and TLS; an environment proxy is still used |
| [0059](0059-idempotency-key.md) | `Idempotency-Key` on the control plane's POST endpoints: reserved before running, first response replayed for 24 h, an unknown result never run again; other POSTs refuse the header |
| [0060](0060-forge-mcp-server-read-and-validate.md) | MCP server of the Forge for coding agents (stdio): thirteen tools that read and validate; no write exists; what it returns is reduced because it goes to a model provider |
| [0061](0061-human-feedback-on-evaluation-answers.md) | People vote (thumbs up or down) on kept evaluation answers: append-only, no free text, never read by the gate; agreement with the checks and the judge shown as counts |
| [0062](0062-votes-on-real-requests.md) | The caller that made a real request votes on its answer (test chat, applications with their key): no text, append-only, counted apart for apps and studio, never read by the gate |
