# Known issues and limitations

Status as of 2026-12-15. M0–M3 are done; M4 (evaluation and release) and M5 (sign-in, roles, tenants) are in progress.

## Product limitations (by design at this milestone)
- **Partial execution.** 23 components have runtime adapters: HTTP entrypoint, bounded agent (tool loop), response,
  session and long-term memory, Gemini/OpenAI/Anthropic/OpenAI-compatible models, embedding provider, Qdrant, dense
  and hybrid retrieval, TEI reranker, upload, PDF/TXT parser, parser over HTTP, recursive chunker (two versions),
  indexer, MCP toolkit, input and output guardrails, and the evaluator bundle. Only `model.gemini` is `implemented`
  (live run recorded in PROGRESS.md); the others stay `experimental` until a live run is recorded for them. 12 more
  are `planned`: shown in the catalog, not runnable.
- **Default model IDs can age.** Empty Gemini `modelId`s run with defaults checked on 2026-12-07; a run records the
  effective model, but a saved version without a pinned ID follows the default of the installed release. Pin a model
  for reproducible runs. Dataset, policy, CI-gate, alert and telemetry nodes in a design are design-only (run traces
  are exported by the API itself, see docs/telemetry.md) and block a run if they sit on the request path.
  Provisioning infrastructure is not available: a release only changes which saved version answers (ADR-0028).
- Only **saved revisions** execute; drafts never do. The serving path must be `runtime.http → [security.input] →
  agent.bounded → [security.output] → runtime.response`.
- **Guardrails are pattern-based (ADR-0013).** Prompt-injection detection is a risk signal: it catches common
  phrasings (English, Portuguese) and misses paraphrases; flag mode is the default. PII redaction covers e-mail, phone,
  payment card, CPF and US SSN patterns, not names or addresses. With an output check, answers are not streamed.
- **Anthropic has no embedding API**: Anthropic designs with documents need an embedding provider from another vendor.
- Newer Gemini models ignore `temperature`; Anthropic API version 2026-10-21 rejects it (the adapter refuses explicitly).
- Context budgets and chunk sizes use an approximation of **4 characters per token** (labelled in the UI/manifests).
- PDFs without a text layer (scans) fail with "OCR not supported"; PDFs with almost no text (mostly images) are
  indexed with a warning on the document, since only that little text can be searched. Encrypted PDFs are refused.
  Documents indexed before this check show no warning until they are uploaded again.
- **A reindex rebuilds the whole knowledge base.** It parses, chunks and embeds every indexed document again from
  the stored original (BACKLOG M2-F2), so it costs one embedding call per chunk and calls the parser service again for
  each document. Uploads, deletes, visibility changes and retries answer 409 until it finishes. The previous
  collection is dropped right after the alias swap; a query in flight at that instant can fail once.
- Usage numbers are **provider-reported** token counts. **Cost is an estimate** (ADR-0022) from a dated price table
  kept in the repository: it goes stale when a provider changes prices until the table is updated; cached, batch and
  regional prices are not applied; embeddings, tool servers and infrastructure are not included; models not in the
  table (local, custom endpoints) have no cost. Runs and scores recorded before migration 0007 have no estimate.
- **Wizard designs are rule-based** (ADR-0007). A planner model only interprets a free-text description into the
  wizard's answers (ADR-0014), and only when you choose one; small local models (e.g. qwen3:1.7b) often misread the
  description or break the JSON contract, which falls back to keyword rules. The wizard does not estimate cost,
  latency or capacity.
- **Planner answers can vary between calls** (ADR-0015/0016). Three samples are voted item by item and only what a
  majority agrees on is used; identical requests are served from the cache for 24 h. Agreement is not correctness:
  samples can agree on a wrong answer (accuracy measured in PROGRESS). A value inside the allowed range can still be
  a poor choice; the diff shows the reason and the vote, and adjustments are off by default (a checkbox applies them).
- **Planner cache and limits are per API process, in memory**: lost on restart, not shared between replicas.
- **Capacity**: no estimates are shown. The wizard does not estimate cost before a design runs.
- **Validation is structural only**: it is not evidence of runtime behaviour, latency, quality or cost.
- **MCP tools (ADR-0012, ADR-0017).** Read tools run when allowlisted and declared read-only by the server; write
  tools run only when also listed in `confirmTools` and confirmed by the user, one pending action at a time.
  The approver is the caller that owns the conversation, credential and end user (ADR-0051, ADR-0052); an application
  key allowed to name end users is trusted to name them correctly. Bound values (e.g. a phone) never reach the model, but
  tool results do (the booking example echoes the customer's name). Confirmation by reply understands short
  Portuguese and English yes/no words only; the button works in any language. The platform's own replies come in
  English or Brazilian Portuguese (`language` on the agent, ADR-0024); the wizard does not set it yet. A model call is retried once; the
  session purge runs hourly in each worker process. The booking example server is SQLite, single process, fictional.
  A server can still lie about being read-only: allowlist only servers you trust. Resources, prompts, stdio servers
  and OAuth to MCP servers are not supported; a static bearer token by reference is. One MCP session per request (no
  pooling). With tools on offer, the answer is shown when it is final instead of word by word. Tool-calling quality
  depends on the model: small local models sometimes add a `[n]` citation to a tool result (flagged as an invalid
  citation) or skip the tool.
- **The Forge's own MCP server reads and validates only (ADR-0060).** It is local (stdio); claude.ai cannot reach it. What
  it returns, including a design's instructions, goes to the model provider of the agent that connects.
- **Run deadline.** An agent run has 30 s by default (`deadlineMs` on the agent); a slow hosted model can spend most
  of it on one call (22 s seen on Gemini, 2026-12-08), so tool-heavy conversations may need a higher `deadlineMs`.
- **Provider error messages are kept sanitized, not verbatim**: quoted values that are not field paths, token-like
  strings, the provider's own key and personal data patterns are removed, and the message is cut to 300 characters.
  This is pattern-based; it lowers the chance of payload in logs, it does not prove there is none. Run steps never hold
  prompts, tool arguments or results (an opt-in debug capture is BACKLOG M4-4).
- **Offline evaluation (ADR-0018)** checks behaviour deterministically. The `dataset.*` and `ci.gate` design nodes
  are still design-only: datasets and the gate live in the API and the CLI. Evaluations run in their own worker lane (ADR-0042), one at a time by
  default (`IAKARE_WORKER_LANES`). Each turn is a real provider request (cost); an evaluation of a slow model can hit the agent's
  run deadline, reported as `agentTimeoutRate`, apart from provider errors (M4-11). Without a declared sandbox, confirmed writes are simulated
  and the model is told so, which can change what it says next.
- **Local release (ADR-0028).** Only the `local` environment exists, and the only change applied is which saved
  version answers requests that name none: nothing is started, created or deleted. "One apply at a time" is a check
  before the operation is recorded, not a lock. The approver is the signed-in user in OIDC mode
  and `local-user` in local mode. `verify` runs the probes only; there is no smoke request yet. A model the
  provider does not list is a warning, not a failure.
- **Wizard files (ADR-0031).** The chunking suggestion is a rule on unit lengths, not a measurement; the chunker
  cannot split at headings or keep table rows with their header (M3-21). Headings in plain text and PDFs are guessed
  from short lines. The language guess knows English, Portuguese and Spanish. PII is counted by the guardrail's
  patterns, which can mistake one kind for another (a phone number that passes the card check). Files are read one
  at a time, 10 at most.
- **Golden set (ADR-0030).** Generated cases are single-turn. Documents are sampled evenly, not by structure
  (M3-13). Exact match rarely holds for sentence-length answers. The planner's questions are only as good as the
  passages and the model: review them before trusting a gate. The studio offers the documents the Run panel's user may
  read; an editor who asks as someone else (recorded, ADR-0052) can select that person's private documents.
- **Label-based metrics (ADR-0029).** Binary relevance by document only (no graded labels, no precision@k, no
  passage labels), offline only, and measured through the agent: the retriever is not evaluated on its own.
- **Cost budgets are estimates (ADR-0026).** `maxCostUsd` is checked after each model call, so a run can exceed it
  by the one call that reached it; `maxDailyEvaluationCostUsd` does not count online scores still queued. Both rely
  on the dated price table, refuse what cannot be priced, and ignore embedding calls. `maxTokens` bounds each model
  call, not the whole run.

- **Run traces (ADR-0019).** Built when a run ends: a run in progress is not visible in the trace backend, and a
  crash before the background flush loses those spans (the database row stays). The OTel GenAI conventions are
  incubating and may rename attributes. Langfuse gets no input or output unless `IAKARE_LANGFUSE_CONTENT=redacted` (question and answer, redacted,
  ADR-0040); capturing prompts and tool data for debugging is M4-4.

- **Judged and online evaluation (ADR-0021).** A judge's score is a model's opinion, not truth: no calibration set or
  human review sampling yet, and scores from different judges are not comparable. With no judge set, the answering
  model judges itself (ADR-0023), labelled self-judged: a known bias in its own favour. The wizard does not suggest a
  judge from another model yet, so its designs start self-judged. Scores from before migration 0008 have
  `selfJudged` null (not recorded). Online scoring runs in the API
  process (one queue per process, no sharing between replicas); scores waiting when the process stops are lost and
  marked `interrupted`, because the content is never persisted. The OTel GenAI conventions moved to the
  `semantic-conventions-genai` repository (status Development); `opentelemetry-semantic-conventions` 0.67b1 still
  ships the same names, marked deprecated there.

## Security
- **Two authentication modes (ADR-0032).**
  - **Local mode** (the default) has no login: one user, admin of the tenant `IAKARE_TENANT_ID`. The API refuses every
    client except loopback and the Compose network.
  - **OIDC mode** (`IAKARE_AUTH_MODE=oidc`, PostgreSQL only) checks bearer tokens and takes roles from memberships.
    The first admin is granted with `python -m iakare_api.dbadmin grant`; after that, admins of every project use the
    studio's *Members* screen (ADR-0055).
  - The studio signs in through the API (ADR-0054). A person with roles in several tenants picks one in the account bar
    (ADR-0056). The choice is per browser: two tabs follow whichever was chosen last once they reload.
  - A role goes only to someone who has signed in once; there are no invitations ahead of time. Only admins of every
    project manage members. A person whose role was removed while the studio is open sees errors until they reload.
  - Signing out at the identity provider does not end a studio session at once; it ends at its idle (60 min) or
    absolute (8 h) limit.
  - OIDC mode has not been run against a real identity provider yet (A5). The tests use a local key pair, and the
    production package (ADR-0053) was checked against a test provider with a private CA, not a real one.
  - Application keys' rate limit is shared by every API replica through the database (ADR-0057). It estimates the
    last 60 seconds from two per-minute counters, so it can be off by a few requests near a minute boundary, and it
    needs the replicas' clocks synchronised.
  - Monthly budget alerts (ADR-0045) are recorded and shown in the studio and the API only; nothing sends them to an
    e-mail, webhook or chat yet.
  - Tenant scoping exists in every query and, on PostgreSQL, also as row-level security for a non-owner role. On
    SQLite the application filter is the only barrier.
- Secret detection (inline secrets) is heuristic (key names + common token formats); it is a guard, not a guarantee.
- **The end user for document ACLs.** `X-Iakare-Principal` selects which documents a request may retrieve.
  - Local mode trusts it (default `local-user`).
  - In OIDC mode the default is the signed-in user. Another value is accepted from an editor of the project only, and
    is recorded on the run and in the audit log (ADR-0052).
  - An application key is anonymous unless it was created to name the end user; then the calling backend is trusted
    to name them (ADR-0051).
  - ACL filtering itself is real: a Qdrant payload filter, then a database re-check.
- Secret store: Fernet envelope encryption with the master key in `IAKARE_SECRETS_MASTER_KEY` (outside the database).
  Without it, credentials cannot be stored (explicit 503). Losing the key makes stored credentials unreadable; rotation by
  listing several keys (ADR-0010). No external KMS yet.
- SSRF guard: user-supplied endpoints (models, MCP servers, parsers, rerankers) connect only to an address the guard
  checked (ADR-0058). Behind an outbound proxy (`HTTPS_PROXY`) the proxy resolves the name, so the proxy must restrict
  destinations. Private addresses are allowed by default
  (`IAKARE_ALLOW_PRIVATE_ENDPOINTS=true`, for local model servers); metadata and link-local are always blocked.
- **Where content is stored.** Runs (`runs` table) store metadata only (no prompt, answer or document text). Content is
  stored only:
  - in `session_turns`, when the design includes `memory.session`, per conversation owner (ADR-0052);
  - as customer facts the customer confirmed, sealed, when the design includes `memory.longterm` (ADR-0041/0043);
  - as evaluation answers, redacted and sealed, for a few days, when a project admin opts in (ADR-0050).
- **Votes on evaluation answers are not blind (ADR-0061).** The voter sees the automatic verdict next to the answer. With
  sign-in, voters are shown by user id, as elsewhere in Quality.
- **A vote on a real request shows no text (ADR-0062).** It points to a run (version, model, steps), not to what was asked
  or answered. An application key that does not name its users votes for all of them as `anonymous`.

- **One parser per pipeline (ADR-0033).** A corpus that mixes PDFs and CSVs needs two stacks until a routing node
  exists. `parser.http` sends the document's bytes to the service you configure: it is egress to that endpoint.
- **The recursive chunker does not split at headings.** `chunker.recursive@0.1.0` can leave a heading as a chunk of
  its own (no data, but ranked first); move such designs to 0.2.0, which keeps a Markdown heading with the text after
  it. On either version a long section is still cut by size and only its first chunk carries the heading; headings
  that are not Markdown (`#`), such as those of a PDF text layer, are not recognised. Splitting at headings is the
  planned structure-aware chunker (BACKLOG M3-21). After changing the version, save the design and reindex: the
  stored originals are chunked again, no upload needed.
- **HITL actions (ADR-0034).** *Reviewed* means an editor of the project approved the case; the server records who and
  when (ADR-0049). The source check finds the expected text as
  whole words: a right label worded differently from every passage is flagged, and the reviewer decides. Deployment
  approvals and tool confirmations are not in the queue yet (BACKLOG M4-17).
- **Retrieval labels are per document.** `recallAtK`, MRR and nDCG compare document names, so they read 1.0 when
  only a heading-only chunk of the right document was retrieved. Read them with the answer checks.

## Technical debt
- TypeScript IR types are hand-maintained (`apps/web/src/ir/types.ts`) — BACKLOG M1-D1.
- Subgraph public ports / parameter bindings are not editable in the UI (YAML only) — M1-D2.
- The Playwright flow (`npm run e2e`) is not a CI gate: it needs the local model profile (≈1.5 GB of models, CPU inference) and small models are not deterministic. Run it on demand — M1-D5.
- `Idempotency-Key` covers the control plane's creating POSTs, not `invoke`; other POSTs refuse the header (ADR-0059).
  The studio and the CLI send it, and repeat a request only when no answer came.
- Semantic hash does not inject schema defaults: `{}` and `{"x": <default>}` hash differently (ADR-0002).
- `window.prompt`/`confirm` are used for revision message and new-stack name.
- Auto-layout is a simple layered layout; large graphs place many sources in one column.
- Job worker (ADR-0011, ADR-0042): lanes per job kind, in the API process or in separate `python -m iakare_api.worker`
  processes; conditional claims prevent double execution, but there is no priority within a lane and no per-tenant
  fairness. Uploads are stored in the database (`document_blobs`): 2,000 small sheets are fine (ADR-0042), large
  corpora are not.
- API endpoints use synchronous SQLAlchemy sessions inside async handlers for runtime calls (short blocking DB calls on
  the event loop). Acceptable locally; revisit with an async driver before load tests.

## Environment notes
- Local Node 24.11 is below jsdom 31's engine range; web tests run in the Node environment (pure logic), so jsdom is not used.
- `typescript` pinned to 6.0.3 (typescript-eslint 8.74 does not support TS 7 yet).
- **Small local models make mistakes.** The local profile uses a 1.7B-parameter model so it runs on a laptop CPU. On the
  four sample questions it answered all correctly with thinking on (4–13 s each) and three of four with
  `reasoningEffort: none` (~1 s); larger models need more memory. Citations are checked: a citation to a passage that was
  not retrieved is reported as invalid, never shown as a source.
- **Local mode has no login.** Anyone who can reach the web port can use the stored keys and documents. Keep the ports
  bound to 127.0.0.1 (the Compose default). For a shared installation use OIDC mode and the production package
  (docs/runbooks/install.md).
- **Streaming falls back to one chunk** for Anthropic (no streaming adapter yet); the answer is complete either way.
