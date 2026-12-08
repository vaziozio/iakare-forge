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

**Status 2026-12-07** (ADR-0009/0010/0011, evidence in PROGRESS.md):
M2-1 done (write-only Fernet envelope store; "test connection" = model discovery) · M2-2 done with contract fixtures;
live check opt-in (`tests/live`) · M2-3 done (resolved-IP matrix; DNS-rebinding window documented) · M2-4 done
**without Redis** (DB outbox + in-process worker, ADR-0011) · M2-5 done (PDF text layer/TXT; OCR unsupported) ·
M2-6 done (Qdrant payload filter + DB re-check) · M2-7 done for the agent→model(+retrieval, memory) path; budget in
cost is unsupported (no verified prices), cancellation = deadline · M2-8: 15 components `experimental` +
`executable`; none `implemented` until a live provider run is recorded.

| ID | Follow-up found in M2 | Priority | Note |
|---|---|---|---|
| M2-F1 | Authentication: replace the trusted `X-Iakare-Principal` header with OIDC subject | P0 before network exposure | M5 scope |
| M2-F2 | Re-chunk on reindex when chunker config changes (today reindex re-embeds stored chunks) | P1 | |
| M2-F3 | Pin resolved IP for OpenAI-compatible calls (close DNS-rebinding window) | P1 | custom transport |
| M2-F4 | Streaming answers (SSE) | P2 | |
| M2-F5 | Playwright flow: wizard → run panel → upload → ask (with fake provider profile) | P1 | extends M1-D5 |

## M2.5 — Local, private and easy to try
| ID | Item | Priority | Acceptance |
|---|---|---|---|
| M25-1 ✅ | Live Gemini run recorded in PROGRESS; promote verified adapters to `implemented` | P0 | Owner's key entered in the UI, never by the agent |
| M25-2 ✅ | Optional Compose profile with a self-hosted, OpenAI-compatible model server (chat + embeddings); verify image version, licence and endpoints first | P0 | Demo answers with citations with no API key and no egress. Checked 2026-12-07: Ollama v0.40.21 (MIT) image is ~3.5 GB; llama.cpp server (MIT) is lighter but needs one server per model; embedding.provider also needs a `baseUrl` field for compatible endpoints |
| M25-3 ✅ | Playwright flow on the local profile (M2-F5) | P1 | On demand, not a CI gate: real models are slow and non-deterministic. A deterministic stub-provider variant could gate CI later |
| M25-4 | First GitHub CI run, badge, cited-answer screenshot/GIF, tag v0.2.0 | P1 | Owner authorises the push |
| M25-5 ✅ | PII redaction guardrail before egress (moved forward from M3 guardrails) | P2 | Tests with synthetic PII only |

## M3 — MCP, agent, wizard, harness

| ID | Item | Priority | Acceptance |
|---|---|---|---|
| M3-1 ✅ | MCP Streamable HTTP client (official SDK 2.3.0), discovery, allowlist/denylist, effect from annotations (restrict only), schema pinning, argument validation and budgets before the network | P0 | ADR-0012; refusals never reach the server (tests) |
| M3-2 ✅ | Demo MCP server (fictional orders, read + destructive tool, bearer, DNS-rebinding protection) in Compose | P0 | CI smoke discovers it over the network |
| M3-3 ✅ | Bounded agent loop with tool calling (OpenAI/compatible, Anthropic, Gemini), stop reasons, tool events in the stream | P0 | Live run with local qwen3:1.7b + demo server (PROGRESS) |
| M3-4 ✅ | Input/output guardrails (size, injection signals, citation check, PII redaction before egress) | P0 | Unblocks Balanced/Robust designs (ADR-0013) |
| M3-5 ✅ | LLM-assisted wizard: structured JSON validated by the harness, one repair, rule-based fallback | P1 | No private document sent without consent (ADR-0014); live Gemini run in PROGRESS |
| M3-5b ✅ | Planner adjustments: features and allowlisted settings per template, schema-checked, diff on the card | P1 | ADR-0015; live Gemini run in PROGRESS |
| M3-5c ✅ | Planner consensus (3 samples voted per item), temperature where honoured, in-memory cache, single-flight, limits, provenance | P1 | ADR-0016; accuracy and stability measured live (PROGRESS) |
| M3-10 | Specialised planners per concern: separate requests (or agents) for data/RAG, guardrails (input/output validators), tools, evaluation/gates, each with its own narrow prompt, closed schema, consensus and cache entry; run only the sections the use case needs; the deterministic builder and harness keep cross-section consistency | P1 | Measured with `examples/planner-eval` against the single planner: design stability with tailoring above 5/12, accuracy not lower, tokens per interpretation reported |
| M3-11 ✅ | Re-record `docs/assets/wizard-planner.gif` with the consensus UI (votes, cache notice, unused suggestions) | P3 | GIF matches the current wizard |
| M3-12 ✅ | Default of the "Apply planner adjustments" checkbox: **off** (owner's decision, 2026-12-08), so the first design is the plain template; revisit after M3-10 | P2 | Owner's decision, based on the PROGRESS measurement |
| M3-13 | Wizard: sample the input documents so the planner can suggest the chunking strategy (size, overlap, splitter by structure: headings, tables, pages); profile computed locally (pages, text density, headings, tables, language), excerpts sent only with explicit consent and a preview | P2 | Suggestion checked like any adjustment (ADR-0015); compared on retrieval metrics with `examples/planner-eval`-style measurement; no private document sent without consent |
| M3-8 | Wizard: requirement files (metadata processed locally, preview and consent before sharing content) | P2 | Spec 02 step 3 |
| M3-9 | Canvas assistant: JSON patch with diff, Apply to draft or Reject | P2 | Spec 02 "Assistente no canvas" |
| M3-6 | Human approval of write tools bound to exact arguments, tool hash, user and expiry | P1 | First version done with M3-15 (ADR-0017): the approver is whoever holds the session id; tie it to an authenticated user after login (M5) |
| M3-7 | Live tool-calling runs for Gemini, OpenAI and Anthropic | P1 | Gemini recorded live on the M3-14 scenario (PROGRESS 2026-12-08); OpenAI and Anthropic still to record with the owner's keys |
| M3-14 ✅ | **Reference scenario: an agent with actions, run locally.** An example MCP booking server in `examples/` (fictional salon: services, staff, opening hours, bookings), in a Compose profile. Read tools `list_services`, `find_slots`, `my_bookings`; write tools `book`, `cancel`, annotated as such; date resolution and double-booking prevention in the server, with an idempotency key on writes. Nothing domain-specific in `packages/` or `apps/` | P1 | In the Run panel, a conversation in Portuguese answers an FAQ with a citation, books only after the user says yes, cancels, and never books twice when the confirmation is repeated |
| M3-15 ✅ | Write tools with confirmation (needs an ADR). A write tool can be allowed explicitly in the Inspector. When the model calls it, the runtime does not execute it: it creates a pending action bound to the hash of the exact arguments and of the tool schema, the session and an expiry. Only the user's confirmation runs exactly that action, once, with an idempotency key. The Run panel shows the pending action and its outcome | P1 | Tests: changed arguments, an expired action, another session or a replayed confirmation are all refused; nothing is written without confirmation; writes stay denied unless explicitly allowed |
| M3-16 ✅ | Agent instructions: honour `systemPromptRef` (ignored today; the prompt is fixed in `rag.py`). A versioned prompt per stack, editable in the Inspector, whose hash is recorded on every run; the platform's safety rules stay appended and cannot be removed | P1 | A run records the prompt version and hash; an edit creates a new version |
| M3-17 ✅ | Time context: timezone and current time (locale: not yet) in `ExecutionContext`, set per stack, given to the model in the instructions and passed to tools; UTC internally | P1 | "Tomorrow at 3 pm" resolves correctly across a day boundary and a timezone (tests with a fixed clock) |
| M3-18 ✅ | Typed session state: the pending action (M3-15), and values from the conversation (customer name, phone) bound to tool arguments without going through the model, so that PII redaction and tools do not conflict. A job deletes expired session turns and state (today the TTL only filters reads); a session can be deleted; session ids are generated by the server and cannot be guessed | P1 | The state survives across turns and is isolated by stack and session; expired rows are removed (test) |
| M3-19 ✅ | Conversational output guardrail: clarifying questions (no factual claim) pass, while factual claims (prices, policies) still need a valid citation or a successful tool call; the mode is part of the design and reported in the result | P1 | "Which service would you like?" is not withheld; a price without a citation still is |
| M3-20 | OAuth (or another documented authorisation) for MCP servers, so that a real calendar can be plugged in (today: Streamable HTTP with a bearer only; stdio and OAuth are unsupported). Verify the MCP authorisation spec and the SDK first | P2 | Credentials by reference only; tokens never reach the browser, logs or the IR |
| M3-21 ✅ | Provider error diagnostics: keep the HTTP status, the provider's error code, its request id and a sanitized message (no quoted values, tokens, the provider's key or personal data patterns; at most 300 characters) on the failed span, in the log line and in the error response; record retry attempts; expose a run's steps (`GET /stacks/{id}/runs/{runId}`) and show them in the Run panel when a run fails | P1 | Tests: a 400 keeps `INVALID_ARGUMENT` and a field path while the question, name, phone and key appear nowhere (span, log, response); checked live with a Gemini 404; it then revealed the cause of the intermittent Gemini 400 (a server deadline under 10 s), now fixed |
MCP Streamable HTTP via official SDK (pinned), demo read-only MCP server, allowlist + deny writes, bounded agent loop,
session memory, guardrails, wizard (Gemini default; OpenAI/Anthropic/custom selectable; structured JSON output validated
by the harness; one repair attempt; deterministic template fallback), capacity/cost estimators with explicit unknowns.

## M4 — Telemetry, evaluation, compiler

| ID | Item | Priority | Acceptance |
|---|---|---|---|
| M4-1 | Online and offline evaluation. **Offline:** run a versioned dataset against a saved stack revision, with deterministic metrics plus a judge subset, and record score provenance (dataset version, judge model, prompt version). **Online:** sample real requests at the design's `sampleRate`, deduplicate them, score them in the worker and attach the scores to the trace. Both feed the CI gate. For agents with tools and actions, the cases, assertions, isolation, comparison and policies are M4-5 to M4-9. | P0 | Spec 18 demo: a regression in the offline run is blocked by the gate; online scores are visible on the traces; no metric is reported that was not measured |
| M4-1a ✅ | Part of M4-1 done (ADR-0021): judged metrics `faithfulness`, `answer_relevance`, rubric `task_success` with provenance (judge component and model, prompt and metric versions); online sampling by run id with the inclusion probability, background scoring, daily cap, scores on the run, the summary and the trace; offline `judgedMetrics` and rubrics gated. **Still open in M4-1:** label-based retrieval metrics (recall@k, MRR, NDCG, exact match) on a dataset with relevance labels and expected answers, human review sampling and judge calibration (cost done: ADR-0022) | P0 | Live: 2 Gemini runs sampled and scored (faithfulness, relevance) with the scores under the run's root span in Jaeger and no content stored; tests: no score without a judge, failure recorded without changing the run, budget, interrupted, offline rubric gated |
| M4-1b ✅ | Estimated cost (ADR-0022): dated price table from the official pages (OpenAI, Gemini, Anthropic), per call with long-context tiers, stored with the table version on runs and judge scores; all-or-nothing totals with a labelled partial sum. **Follow-ups:** embedding cost (ingestion and query), enforcing `maxCostUsd` and `maxDailyEvaluationCostUsd`, cached-input prices when providers report cached tokens, a check that flags a price table older than N days | P1 | Live: an OpenAI run (gpt-6-luna) estimated at $0.0001331 for 1096 in / 47 out tokens, judge scores $0.0000408 and $0.00012; tests: tiers, validity windows, unknown model says why, all-or-nothing, run and offline cost |
| M4-1c ✅ | The answering model judges only when no judge is set (ADR-0023): a judge set to the answering model is refused; without one the answering model judges, labelled self-judged on every score. **Follow-up:** the wizard suggests a judge from another model or provider (today its judge node has no model and falls back to self-judged) | P1 | Tests: fallback online and offline, same model refused, answering node wired refused, default model self-judged, different judge; live: 2 stacks refused, 2 wizard stacks self-judged |
| M4-2 | Wizard golden set. The planner suggests the golden-set size and cases from the description, and from the documents when M3-13 is done and consent is given: questions, expected answer or citation, and the ACL user, including negative and access-denied cases. A review screen shows every generated case, which the user can edit, add, delete or import (CSV, Excel, JSON). The AI-generated set can be exported (CSV, Excel, JSON) and is saved as a versioned dataset. | P1 | Generated cases are labelled as AI-generated until a person edits or approves them; imports are validated against the dataset schema, with errors per row; export and re-import round-trip without loss; the Excel library has a pinned version and a compatible licence; no private document is sent without consent |
| M4-3 ✅ | Run traces as OpenTelemetry: every run exported over OTLP with the same steps as today's spans (GenAI semantic conventions where they fit), the run id, trace id and the API log's correlation id linked; payload off by default; optional Langfuse export. Verify the OTel GenAI conventions and the SDK versions first | P1 | A run shows in a local collector (e.g. Jaeger in a Compose profile) with the same steps; a test proves no question, answer, tool argument or result is exported by default |
| M4-4 | Opt-in debug capture per stack, to diagnose a run with its content: prompts sent, tool arguments and results, raw provider error bodies. Off by default, turned on explicitly per stack with a visible banner and an expiry (e.g. 24 h); PII redaction before storage, encrypted at rest, purged by the retention job, never exported or sent to a model | P2 | Tests: nothing captured while off; redaction applied; rows purged after expiry; the capture can be deleted per run |
| M4-5 ✅ | Agent evaluation cases (part of M4-1, generic, not domain-specific). A case is a scripted conversation: user turns, session values, and decisions on pending actions (confirm or decline), with tags and an expected outcome. Same versioned dataset format as M4-1 (CSV/JSONL import with preview, export), editable in the M4-2 review screen. Spec 06 (datasets), spec 12 (offline agent tests) | P0 | A booking-style case (ask, propose, confirm) and a FAQ-style case run from one JSONL file against a saved revision; the M3-14 scenario is the reference dataset, nothing salon-specific in `packages/` or `apps/` |
| M4-6 ✅ | Behaviour assertions for agents, checked deterministically from the run's spans and result: tools called, and with which arguments (exact, subset or schema); a write proposed and not executed; executed only after the confirmation; no write without confirmation; refusals and blocked calls; step and tool-call counts; plus task success with a declared rubric (judge subset). Never HTTP success taken as business success (spec 06) | P0 | Each assertion has a failing and a passing test; per-case results record which assertion failed and why |
| M4-7 ✅ | Isolated evaluation environment: toolkits bound per environment (e.g. an evaluation `baseUrl` for the MCP server) or a mode in which writes are proposed and never executed; state reset between cases (a reset hook the MCP server may expose, declared in the toolkit); a fixed clock and time zone per case. A real write during an evaluation is refused unless the environment is declared as a sandbox (spec 06: never run a real external action by default) | P0 | Tests: an evaluation against a non-sandbox toolkit executes no write; with a fixed clock, 'tomorrow at 10' resolves identically on every run |
| M4-8 ✅ | Compare configurations: the same dataset on N revisions or model settings (e.g. Gemini vs OpenAI), with repetitions per case to measure instability; per case and aggregated: task success, assertion pass rate, latency per step, tokens, provider error rate (503/429/timeouts, from M3-21 diagnostics). Paired differences with a bootstrap interval when the sample allows (spec 06); only measured numbers are shown | P1 | A comparison report lists denominators, missing data and versions; a flaky case is visible as such |
| M4-9 ✅ | Agent policies in the CI gate (M4 gate CLI, JUnit): e.g. "no write without confirmation: 100%", "task success >= X over at least N cases", "provider error rate <= Y"; missing evidence never passes | P0 | An intentional regression (a write executed without confirmation, or a drop in task success) fails the gate |
| M4-10 | Run content in traces, decided by the design (ADR-0020, proposed). The `telemetry.otlp` node becomes executable: with `redactPayloads=false` on a saved version, its runs export their content as OTel GenAI attributes (input and output messages, system instructions, tool arguments and results), exactly as the flow handled it: redacted when the design has a PII guardrail, untouched when it has none. Secrets are never exported. An external trace endpoint with content on needs the same egress consent as a hosted model; the wizard recommends a PII guardrail when PII or private documents are declared and content is on | P1 | Tests: nothing exported by default (ADR-0019 behaviour); content exported with `redactPayloads=false`; redacted text when a guardrail is in the flow; no secret ever exported; egress consent required for an external endpoint; truncation flagged; Langfuse shows input/output in a live run |
| M4-11 | Evaluation report: separate the agent's own deadline from provider errors. Today any turn with an error code counts in `providerErrorRate`, so a `timeout` caused by the design's `deadlineMs` fails a provider-error policy (live run of 2026-12-08: 5/24 turns). Report `agentTimeoutRate` apart and keep `providerErrorRate` for provider codes (unavailable, rate limited, provider timeout) | P1 | Tests: a deadline timeout counts in the agent rate only, a provider 503 in the provider rate only; existing policies keep working; docs/evaluation.md updated |

OTLP ingestion + normalization, Langfuse adapter, datasets (versioned), deterministic metrics, Ragas/DeepEval subset,
policy engine + CI gate CLI (exit 0/1/2, JUnit), compiler → DeploymentPlan with plan hash, approvals bound to hash,
local apply/verify. Demo of `docs/spec/18-acceptance-demo.md` end to end.

## M5+
Auth (OIDC) + RBAC + PostgreSQL RLS, tenant isolation tests at DB level, load tests, Datadog export, OpenTofu (M6), marketplace (M7).

| ID | Item | Priority | Acceptance |
|---|---|---|---|
| M5-1 | Channel entrypoints (generic): an inbound adapter (webhook) that maps the identity the channel verifies (e.g. a phone number) to a server-side session, session values and the approver of pending actions, and sends the answer back; signature verification of the channel's webhooks; per-channel rate limits. First adapter chosen after verifying the channel's official API and terms (e.g. WhatsApp Cloud API) | P1 | Tests with recorded, sanitized fixtures: a forged signature is refused; two senders never share a session; a confirmation from another identity does not run the action |
| M5-2 | Scheduled and proactive triggers: run an agent from a schedule or an event (e.g. a reminder before an appointment), with the same limits, guardrails and confirmation rules as a conversation, an opt-out per recipient and a record of every outbound message | P2 | A scheduled run is traced like an interactive one; no outbound message without a recorded trigger; opt-out respected |
| M5-3 | Human handoff as a run state: the agent (or a rule) hands the conversation to a person; the session pauses the agent, the person answers from a queue, and the agent can resume with the history. Extends the spec 12 run states (`waiting_approval`) with a handoff state | P2 | Tests: a handed-off session gets no agent answers until it is released; the handoff and its reason are traced |
