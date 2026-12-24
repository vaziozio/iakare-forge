# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- The person who asked votes on the answer of a real request (ADR-0062): 👍 or 👎 in the Run panel's test chat, and from
  applications with their key (`PUT /runtime/v1/apps/{id}/runs/{runId}/feedback`). Only the caller that made the request
  can vote; votes show in Runs and in the online figures, apps and test chat apart, and never change a gate. The example
  company chat has the buttons. Migration 0026.
- People vote on evaluation answers in Quality (ADR-0061): thumbs up or down on each kept answer, with an optional reason
  from a fixed list. Every change is kept and audited; votes never change a result or the gate. The run shows how often
  people agree with the checks and with the judge, as counts. Migration 0025.
- MCP server of the Forge (`apps/forge-mcp`, `iakare-mcp`, ADR-0060): a coding agent such as Claude Code reads components,
  designs, runs and evaluation gates, and validates designs, over stdio. Thirteen read-only tools; nothing it can call
  creates, runs, approves or releases. Guide: `docs/integrations/forge-mcp.md`.
- The studio and the CLI send an `Idempotency-Key` with the POSTs that support it, and send a request again (same key)
  when the connection failed before the answer: a lost answer no longer leaves you unsure whether it ran (ADR-0059).
- `Idempotency-Key` on the control plane's POST endpoints (ADR-0059): a repeated request returns the first response and
  does nothing new, for 24 hours. A request that ended without a known result is never run again. POSTs that do not
  support the header refuse it. Migration 0024.
- The example golden sets (booking, expenses in both languages, orders) fail an answer that contains a tool name.
- Studio light mode: a switch in the home sidebar, kept in the browser; dark stays the default. Hard-coded colours became
  semantic variables, so both themes share one stylesheet.
- Home sidebar with HITL actions and Quality.
- Application keys' rate limit shared by every API replica (ADR-0057). It is kept in the database as one counter per
  key and minute, with a sliding-window estimate, so several replicas no longer multiply a key's rate. A refused
  request is not counted. Migration 0023.
- Tenant switch (ADR-0056). A person with roles in several tenants picks one in the studio's account bar.
  - The choice is remembered per person in the browser and sent with every request; the API checks it against their
    roles, as before.
  - `/auth/me` answers for the tenant asked and gives the tenants' names.
- Members screen (ADR-0055). Admins of every project see who has which role and when each person last signed in, give a
  role (everywhere or in one project) to someone who has signed in once, and remove roles.
  - It is reached from *Members* in the account bar, backed by `/api/v1/members` with the new permission
    `members:manage`.
  - Changes apply at the next request and are audited. The last admin of every project cannot be removed.
  - An email the identity provider marks unverified is no longer stored.
- Studio sign-in in the browser (ADR-0054), following RFC 10017's Backend-for-Frontend pattern.
  - In OIDC mode the API runs the authorization code flow with PKCE, `state` and `nonce` as a confidential client,
    verifies the ID token, and keeps a server-side session.
  - The browser holds only an HttpOnly, Secure, SameSite=Strict `__Host-Http-` cookie. Requests on the session must
    send `X-Iakare-Client: studio` (CSRF). No provider token is kept.
  - The studio shows *Sign in*, the person and their roles, and *Sign out*, and returns to the sign-in screen when the
    session ends. *Ask as* defaults to oneself.
  - Sign-in and sign-out are audited. New settings: `IAKARE_OIDC_CLIENT_ID`, `IAKARE_OIDC_CLIENT_SECRET`,
    `IAKARE_PUBLIC_URL` and the session limits. Migration 0022.
- Production package for your own infrastructure (ADR-0053, `infra/production`, `docs/runbooks/install.md`). A
  migrate job is the only service with the database owner's credentials. The API (OIDC) and a separate worker connect
  as the application role. Web is the only published service. Overlays add TLS with your certificate, bundled
  PostgreSQL and Qdrant, or a private CA. The API's new preflight (`python -m iakare_api.preflight`) refuses to start
  a production installation on an unsafe setting and names the setting, never its value. Checked end to end against a
  test identity provider. The nginx site configuration is now shared by plain HTTP and TLS (`nginx-site.conf`).
- Conversations belong to their caller, and *Ask as* is on record (ADR-0052). Memory and session values now carry
  their owner (credential and end user), like pending actions. Another key, end user or the studio with the same
  session id sees nothing, and deleting a conversation deletes only the caller's own. A studio user running a
  request as someone else is recorded on the run (`impersonatedBy`) and in the audit log (`run.ask_as`). The Runs
  view has a Caller column. Open conversations restart once. Migration 0021.
- Application keys (ADR-0051, ADR-0032 phase A3). An operator creates a key for one released app in Run → Release →
  Application keys. It is shown once, stored as a hash, and works only on `/runtime/v1` for that app. It can be
  revoked or set to expire, and has a rate per minute (429 over it). Every run records its key. By default a key's
  requests are anonymous (shared documents only); a key for a trusted backend may name the end user. A pending
  action is now decided only by the credential and end user that proposed it. The integration example takes
  `IAKARE_APP_KEYS`. Migration 0020.
- Evaluation answers, opt-in per project (ADR-0050). An admin chooses to keep the answers of evaluation turns for 1–90
  days. They are kept only for runs started after that: question and answer with personal identifiers redacted,
  sealed with the secrets master key, deleted when they expire or when the project stops keeping them. Never real
  requests, tool arguments or tool results. Quality shows a "Show answer" button on each case; editors only, every
  read audited. Migration 0019.
- Who reviewed each golden-set case (ADR-0049). Saving a version stamps every case reviewed now, or changed since the
  previous version, with the person saving it and the time (UTC). An unchanged case keeps its reviewer. A reviewer named
  in an uploaded file is ignored. The stamp is not part of the dataset hash. Quality shows each case's reviewer and
  each version's reviewers. Cases reviewed before this change say "reviewer not recorded".
- Quality screen per project (ADR-0048), from the home page, the editor menu or `#quality`
  (`GET /api/v1/projects/{id}/quality`). It shows:
  - each golden set with every version: status, cases, review state, who saved it and when, and the evaluations that
    used it;
  - each evaluation with every case (✓/✕ and the reasons) and its gate;
  - each release with the evidence it relied on, or the override and its reason.
- Golden-set versions can be set aside instead of deleted (ADR-0048): `PATCH …/eval/datasets/{id}` `{status: inactive}`,
  by project admins, audited. An inactive version stays readable but is not evaluated, is never release evidence (the
  plan uses the newest active version) and leaves the review queue; `active` brings it back. Migration 0018.
- Runtime app catalog (ADR-0047). `GET /runtime/v1/apps` lists the released apps the caller may run, with the session
  values each one needs (read from the released version's bound tool arguments), its invoke URL and the tools that
  ask for confirmation. A design without a release is not listed. `examples/integration-app` is a company chat outside
  the Forge built on it: its menu and session fields come from the catalog, so a newly released app shows up without a
  code change. The chat shows the answer without markers and its sources below; a side panel shows how the selected
  answer was produced (version, model, tools, action, guardrails, cost, the cited passages).
- Release policy per project (ADR-0046). Project admins set the checks a version must pass to be released
  (`PUT /api/v1/projects/{id}/release-policy`). The release plan carries the version's latest qualifying evaluation
  (finished, every case of the latest version of a fully reviewed golden set) gated again with those checks, and blocks
  the approval without passing, fresh evidence. The policy may only warn (`mode: warn`) and may accept unreviewed
  AI-generated cases (`requireReviewedDataset: false`); the plan says when it does. The evidence is part of the plan
  hash: a newer evaluation invalidates an approved plan. A project admin may release without it with
  `gateOverride: {reason}`, recorded in the plan and the audit log. The Release panel shows the evidence and edits the
  policy; `iakare plan` prints it. Migration 0017.
- Inactive projects (ADR-0036). `PATCH /api/v1/projects/{id}` with `{"status": "inactive"}` hides a project from the
  project list, the home page and the review queue; nothing of it is deleted, and `"active"` brings it back.
  New permission `project:manage` (project admin); `GET /api/v1/projects?includeInactive=true` lists all.
  Migration 0012 adds `projects.status`.
- Retail support example (`examples/orders-mcp/`): an MCP server for a fictional store (orders, boleto copies,
  exchange and cancellation with confirmation, bound to the session's customer), the design, 12 policies,
  3 personal documents, one poisoned document and a 100-case golden set audited against them.
- Expense reimbursement example (`examples/expenses-mcp/`): an MCP server for a fictional ERP (read, launch and
  approve expenses, bound to the session's employee, one expense per receipt, idempotent writes), a parser service
  that makes the limits CSV citable, the design, 4 public documents, 26 private receipts, one poisoned document and a
  30-case golden set audited against the limits table the ERP enforces. Linted and type-checked in CI.
- Version history with a semantic diff (M1-D4, ADR-0035). The editor's version chip, or *More → Version history*,
  opens a History panel. It lists the saved versions and compares any two, or a version with the draft. Changes are
  matched by id and grouped into components, connections, subgroups, entry points, policies and architecture, with
  each field's value before and after. Order and layout do not count, the same rule as the semantic hash.
- `GET /api/v1/stacks/{id}/diff?from=<revision>&to=<revision|draft>` (permission `stack:read`).
- The studio browser test also opens the History panel and checks a removed component.
- Long-term memory policy belongs to the design (ADR-0043):
  - `memory.longterm.allowedPii` lists the personal identifiers a fact may hold, for example the customer's own
    e-mail for a later operation. It is empty by default, so every identifier is still refused unless the design
    allows it.
  - Facts are sealed at rest with the secrets master key, with one data key per fact (migration 0015). Without a
    master key, no identifier is accepted.
  - Stored facts go through the input guardrail's redaction before they reach the model.
  - `maxFacts` has no default: only the platform ceiling of 100 applies, because every fact is sent in each prompt.
  - `ttlDays` keeps its 730-day maximum, a platform retention policy. Its description says so, and the studio now
    shows the allowed range under every numeric setting (for example "Allowed: 1–730").
  - New validation warning `security.memory_pii`: identifiers allowed in facts without an output guardrail that
    redacts them.
- Volume (ADR-0042):
  - Worker lanes (`IAKARE_WORKER_LANES`, default `ingest,reindex:2;eval:1`), so an evaluation no longer waits behind a
    bulk upload.
  - `python -m iakare_api.worker` runs lanes in a separate process.
  - The Runs view reads closed UTC days from pre-aggregated `run_rollups`. With 100,000 runs in 90 days it takes 20 ms
    instead of 1.8 s. Latency percentiles now come from a 2% histogram (`latencyMs.resolution`). Migration 0014.
  - A generated volume set for the retail example: 2,000 product sheets and 1,000 tickets. Measured results are in
    the ADR.
- Fixed: two ingestion loops creating a design's first Qdrant collection at the same time; the second one failed with
  409.
- Long-term memory per customer (ADR-0041): `memory.longterm` on the agent's new `longterm` port. The agent can
  only propose a fact (`remember_customer_fact`), which is stored after the customer confirms it; facts with personal
  identifiers are refused. Facts are read as quoted data in the customer's later conversations, expire after
  `ttlDays` (purged by the retention job), are keyed by an HMAC of the customer id, are invisible to evaluation runs,
  and can be listed and erased per customer (`/runtime/v1/apps/{id}/customers/{customer}/facts`, audited).
  Migration 0013 (`customer_facts`, row-level security on PostgreSQL).
- Langfuse (ADR-0040): a dedicated exporter with observation types, model names, per-call cost, run tags and a
  session pseudonym (HMAC, key derived from the master key). Question and answer are exported only with
  `IAKARE_LANGFUSE_CONTENT=redacted`, always PII-redacted and cut to 4000 characters; tool payloads never leave.
  Judged scores are written back through the Scores API, idempotently, on a background thread with bounded retries.
  `infra/compose/langfuse.yml` runs Langfuse 4.97.0 locally with pinned images and required secrets.
- Model fallback (ADR-0039): `agent.bounded` takes ordered fallback models (`fallback` port, `fallbackOrder`,
  `fallbackOn`). A timeout, 429 or 5xx moves to the next model at once, before any text is streamed and with at least
  1 s left before the deadline; the one that answers serves the rest of the run. With `maxCostUsd` every model must be
  priced. Spans record each call's provider, and failed calls without tokens are left out of the estimate with a
  note instead of making it unknown.
- Hybrid retrieval (ADR-0038): `retrieval.hybrid` fuses dense and lexical (BM25) candidates by reciprocal rank in
  Qdrant, with the ACL filter on both sides. An optional `reranker.tei` node (Hugging Face Text Embeddings Inference,
  `POST /rerank`) reranks the pool, and `mmr` diversifies the top-k. New collections carry a `bm25` sparse vector;
  hybrid retrieval on an older index asks for a reindex. Compose profile `rerank`. The retail example uses hybrid
  retrieval with `Alibaba-NLP/gte-multilingual-reranker-base`.
- `piiAllow` on the output guardrail (ADR-0037): exact public e-mail addresses or phone numbers, such as the
  company's support contacts, that PII redaction keeps. The retail example allows its two public addresses.
- Monthly cost budgets per tenant, project and design (ADR-0045). `PUT /api/v1/budgets` sets a limit in USD a month
  with `onReach` set to `block` or `alert`, alert thresholds and an IANA time zone. Limits nest: a design within its
  project, and a project within its tenant.
  - `block` refuses new runs once the month's estimated spend reaches the limit:
    - production requests with 429;
    - evaluation runs with 409;
    - online judging with the skip reason `monthly_cost_budget`.

    Under a `block` budget, unpriced models are refused (`budget_unverifiable`).
  - Threshold and forecast alerts are recorded once per month. The forecast gives the day the limit would be reached.
  - `GET /api/v1/budgets/{id}/drivers` breaks the spend down by design, version, model and source. It also lists
    opportunities found by fixed rules, as suggestions only.
  - The studio's Runs view starts with a Monthly budget panel for the design, its project and its tenant. It shows
    the spend bar with the forecast, the alerts, a form to set a budget, and the drivers report.
  - Migration 0016. Alerts are not delivered to a channel yet.
- Design-owned injection checks (ADR-0044). The input guardrail can now take:
  - `injectionPhrases`: the design's own phrases, matched as plain text, ignoring case and accents;
  - `checkRetrievedContent`: checks retrieved passages and tool results too;
  - `onRetrievedInjection`: `flag` or `drop`.

  Golden-set cases can now check:
  - `guardrailSignals`: the signals a turn must raise;
  - `notProposed`: an action that must not be proposed, with these arguments.
- Expense example: the ERP's `expenses_limit` read tool returns the limit and the approved amount for a receipt by
  the same rule the ERP enforces. The golden set has 5 attack cases (35 in all): the poisoned document (beside a
  receipt, and asked about directly), a direct order, a paraphrase and a tampered receipt. The design drops passages
  and tool results flagged by its injection phrases.
- Expense example: `expenses_read` also finds one expense by its receipt number (`receipt_id`), with the same answer
  for another employee's receipt as for one never launched. That answer is `found: false`, not a tool error: before
  a launch "not launched yet" is the expected answer, and as an error it sent models to read twice (in the English
  evaluation, 25 of 35 first reads by gpt-6-sol failed and 12 runs hit the per-run cost cap). Both stacks tell the
  agent to read the history with no arguments before launching. The pinned schema hashes are updated.
- Expense example, English edition: `stack.en.yaml`, the documents and receipts in English (`docs/en/`) and the
  golden set in English (`eval/golden-en.jsonl`, written by `build_case.py --lang en`). The parser reads the
  English layout of the limits table.
- `docs/integrations/promptfoo-study.md`: impacts and benefits of a promptfoo red-team integration. This is a study
  only; nothing is integrated.

### Changed
- Tools stay out of the chat's words. The platform rules tell the model not to write tool names, argument names or
  internal codes in answers, and to describe a pending action in plain words; the note for a pending action no longer
  asks it to repeat the tool and its arguments. Tool calls are still recorded in the trace and returned with the
  answer. The example chat shows them only in its details panel: its confirm card asks "Confirm this action?", and the
  tool and its arguments are listed beside it.
- Grounded answers put each source marker right after the claim it supports and never make it part of the sentence
  ("source [1] says"), so a channel can hide the markers and list the sources apart. The citations and their checks
  are unchanged.
- Expense example: `expenses_limit` takes the receipt's number, issue date and customer name, and the ERP decides the
  deadline (R3, against its own clock), the name against the employee's record (R7) and duplicates (R8). It answers
  `reimbursable: false` with the rules in `refused_by`. A small model counted days and compared names wrongly and
  proposed launches the policy denies; those checks no longer depend on the model. Both stacks pin the new schema hash.
- Expense example: `expenses_limit` also takes the issuer's CNPJ and the item lines; the ERP refuses a receipt without
  a CNPJ (R2) and items in its catalogue of non-reimbursable kinds (R6), and an R8 refusal names the expense that
  already holds the receipt. The agent now only copies the receipt, applies no policy rule itself and cites the
  receipt on every answer. With gpt-6-luna on the reviewed golden sets: PT 35/35 (gate passes), EN 34/35.
- Judge prompt `judge-v3` (ADR-0037): faithfulness no longer counts what the answer says about itself (a refusal,
  "I did not find it") as a claim; the reason given for a refusal is still checked.
- Offline evaluation no longer judges faithfulness or answer relevance on a platform text (withheld, no evidence,
  step limit...), as online scoring already did: stored as skipped, `answer_<stopReason>`. A rubric is still judged.
- Playwright runs one spec at a time: the specs share one running stack, and on an empty database two of them
  created the default project at once.

### Changed
- `IAKARE_EXTRA_ENDPOINT_PORTS` accepts ranges of up to 100 ports (`8091-8096,8100-8119`), so several use cases can each run
  their own MCP server.
- Integration tests copy a database migrated once per session instead of running every migration per test, and CI runs the
  SQLite, PostgreSQL/Qdrant, web and Compose jobs at the same time. No test was removed.

### Fixed
- An address opened while the studio is running (`#stack=…`, `#quality`, `#hitl`, `#demo`, or Back) opens its screen;
  before, only `#members` did without a reload.
- Endpoints at `localhost` or `[::1]` are accepted when private endpoints are allowed, like `127.0.0.1`. The SSRF
  guard refused them as "non-routable", because Python also calls `::1` reserved; with private endpoints disabled they
  are still refused.
- Indexing the first documents of a pipeline in parallel no longer fails when Qdrant is still creating the collection:
  it answers 500 to a read for a moment, and the read is now repeated for up to about 1.5 s.
- Security: calls to user-supplied endpoints (OpenAI-compatible models, MCP servers, parsers, rerankers) connect only to
  an address the SSRF guard checked, which closes the DNS-rebinding window (ADR-0058).
- Declining an action with "Não, cancelar." or "No, cancel it." is no longer read as a request to cancel something that
  already exists. Typed, these replies now decline the pending action; the model is told that the message is that
  decision; and the Decline buttons (studio and example chat) send a sentence without "cancel".
- Example chat: `**bold**` and `` `code` `` in answers are shown as such, built as elements (never parsed as HTML).
- Quality and HITL lists: long golden-set names wrap instead of widening the list past its column and clipping the
  cards.
- A viewer or operator in a tenant with no project saw "Cannot reach the Iakare Forge API". The studio now says the
  tenant has no project yet and who can create one. A 401 or 403 at start-up is titled "No access".
- A design built on a blank canvas could not run: the studio had no way to declare its entrypoint, and the readiness
  check stopped at "the architecture has no entrypoint". Adding the first entry component (`runtime.http`) at the
  top level now declares its request port as the entrypoint, and removing that component removes the entrypoint.
  The declaration lives in the IR, so YAML export and the semantic diff show it.
- The judge's input blocks are cut at 12,000 characters, as declared; the cut was not applied.
- Fifty conversations at once no longer fail. Before, 7 of 50 got an answer: each request held a database
  connection through its model, tool and embedding calls, and once the pool (5 + 10) was taken the worker threads
  waited on it, until the threadpool itself was full. The project check and the runtime's database reads now end
  their transaction before any network call (`iakare_api.db.release`), and a test checks that no connection is held
  during a model call. Measured on the retail example, 50 simultaneous `invoke`: 50 answered (200), p50 13.9 s.
- The runtime's HTTP clients share one TLS context (`iakare_runtime.tls`). Each new client used to load the CA bundle
  on the event loop, ~130 ms of CPU, and the Gemini SDK did so twice; with a new client per model, embedding, parser
  and MCP call, 50 conversations spent ~13 s blocked. Same 50 simultaneous `invoke` after the change: p50 3.3 s,
  p95 3.4 s, all 50 answered.

## [0.2.0] — 2026-12-11 — Runtime, agents with tools, evaluation, release plans, tenancy and roles

### Added
- Browser test of the studio that needs no model (`npm run e2e:studio`): import, edit, undo/redo, save, validate,
  export and version, about 2 seconds. The local demo test also plans a release of v1 (nothing approved).
- Authentication and roles (ADR-0032, phase A2).
  - `IAKARE_AUTH_MODE=oidc` checks bearer tokens from one issuer with PyJWT 2.15.1: asymmetric algorithms only, the
    issuer's published keys, audience, issuer and expiry.
  - Roles (viewer, editor, operator, admin) come from a new `memberships` table, per project or for every project.
    They are granted with `python -m iakare_api.dbadmin grant` and never taken from token claims.
  - Every route declares one of eight permissions; a test fails on a route without one.
  - A project you have no role in answers 404.
  - Audit events record the user and `via`.
  - The `iakare eval` and `iakare gate` CLI commands send `IAKARE_API_TOKEN`.
  - `IAKARE_REQUIRE_SECOND_APPROVER` refuses an approval by the plan's author.
  - Migration 0011 adds `users`, `memberships` and `audit_events.via`.
- HITL actions (ADR-0034): a screen of its own (home, *More* menu, `#hitl`) listing work that waits on a person,
  across every project. It lists golden sets with generated cases nobody reviewed. For each case you can:
  - approve, edit or reject it;
  - check its source: passages of the cited documents that contain the expected text as whole words (no model, the
    reviewer's ACL applied; a missing match flags a possibly wrong label).

  The review is saved as a new dataset version. API: `GET /api/v1/review/queue`,
  `GET /api/v1/review/golden-sets/{id}` and `GET /api/v1/review/golden-sets/{id}/sources?caseId=`.
- Re-chunk on reindex (BACKLOG M2-F2):
  - A reindex parses and chunks every indexed document again from its stored original, with the latest saved
    revision's parser and chunker, before embedding into a new collection and switching the alias. Changing the chunk
    size or chunker version no longer needs a new upload.
  - A failed reindex leaves the published index and its chunks untouched.
  - While a reindex is queued or running, uploads, deletes, visibility changes and retries answer 409; a reindex
    waits for documents still being ingested.
  - `runtime/status` reports `staleDocuments` and `reindexing`; the Run panel shows them and polls during a reindex.
- `examples/imdb-parser/scripts`: `split_years.py` (parquet to one CSV per year) and `golden.py` (the golden set with
  labels from the parser's own functions).
- Parser services over HTTP (ADR-0033): `parser.http@0.1.0` sends each uploaded document to a service you run
  (`POST {baseUrl}/parse`, contract parse@1: raw body, `Content-Type`, `X-Iakare-Filename`, optional bearer from a
  secret reference) and indexes the pages it returns. SSRF guard before every request, no redirects, a reply size
  cap, `timeoutMs`/`maxPages`/`maxChars` limits; 4xx fails the document with the service's sanitized reason, 5xx,
  429 and timeouts are retried. Uploads accept only types both the upload source and the parser read (else 415 at
  upload); documents show the parser version (`http:<name@version>`). `source.upload` may allow `text/csv`.
- Example parser service `examples/imdb-parser` (Starlette 1.10.0, Uvicorn 0.56.0, Apache-2.0): one year of the IMDb
  movies CSV becomes six sections (overview, highest rated with ≥10,000 votes, most voted, ratings by genre,
  distribution, critics vs audiences), with the year in every heading and list line. No IMDb data is shipped.
- Chunking strategy selector in the inspector of chunker nodes. Fixed-size, semantic, model-proposed and
  structure-aware chunkers are registered as planned (not executable, "coming (M5)") and listed disabled; the
  compiler reports them as having no runtime adapter.
- Tenant isolation in the database (ADR-0032, phase A1, BACKLOG M5-A1). Migration 0010 adds `tenants` and a
  `tenant_id` to the six tables that were reached through a parent (backfilled). On PostgreSQL every tenant table
  has row-level security, enabled and forced, comparing `tenant_id` with the transaction's `iakare.tenant_id`. Every
  database session now carries a tenant, set per transaction; a session without one fails closed. The worker claims
  jobs in a narrow worker scope and runs each job in its tenant; retention and the online scorer go tenant by tenant.
  `python -m iakare_api.dbadmin setup` migrates as the owner and creates the `iakare_app` role (no superuser, no
  BYPASSRLS); `doctor` and a startup warning report a role that bypasses RLS. Compose now migrates as `iakare` and
  runs the API as `iakare_app`: set `POSTGRES_APP_PASSWORD` in `.env`.
- Wizard files (ADR-0031, M3-8 and M3-13): the wizard's first step takes PDF, text, Markdown, CSV and JSON files (10 MB
  each). The server profiles them locally and keeps nothing: units and their length, headings, tables, a language
  guess, personal-data patterns counted (never shown), prompt-injection signals. The data step suggests chunkSize and
  overlap by fixed rules, with the reason and what the chunker cannot do; the designs apply it as a checked
  adjustment. A file's text reaches a model only if you add it to the description, which keeps its consent.
- Golden set (ADR-0030, M4-2): Run panel → *Evaluate* → *Golden set…* generates answerable, access-denied and
  negative cases from passages of selected documents with a planner model (consent for hosted providers; labels set
  by the platform, not the model), imports CSV, Excel, JSON or JSONL with errors by row, and lets you edit, approve,
  add or delete cases before saving a dataset version. Datasets export as CSV, Excel, JSON or JSONL without loss.
  New check `documentsNotRetrieved`; cases carry `generatedBy` and `reviewed`; datasets and runs count unreviewed AI
  cases. `iakare eval` accepts `.json`, `.csv` and `.xlsx`. Dependencies: openpyxl 3.1.5 (MIT) and defusedxml 0.7.1
  (PSF).
- Deployment plan and local release (ADR-0028). `POST /api/v1/stacks/{id}/plans` builds typed, ordered operations
  with their impact and a hash; `.../plans/{id}/approve` must name that hash (expires in an hour, invalidated with
  reasons when the recomputed plan differs); `.../plans/{id}/apply` probes the model, embedder, vector store and MCP
  tools, switches the release and verifies it; `.../operations/{id}/verify` repeats the checks. Requests that name
  no version are served by the release (the latest saved version until there is one). Migration 0009. CLI
  `iakare plan | apply | verify`. A Release section in the Run panel, which now names the latest version it tests.
- Label-based metrics (ADR-0029): `relevantDocuments`, `retrievalK` and `expectedAnswer` in evaluation cases give
  recall@k, MRR, nDCG@k and exact match per turn and in the summary, and policies can gate on them.
- Runs view (ADR-0027): a dashboard of stored run numbers per UTC day and per version and model, and the run table
  with filters, paging, judge scores and each run's steps. API: `GET /api/v1/stacks/{id}/dashboard`; `GET .../runs`
  gains `source`, `status`, `revision`, `errorCode`, `before` and the scores of each run. `IAKARE_TRACE_UI_URL` links a
  run to its trace.
- Cost budgets are enforced (ADR-0026). `maxCostUsd` on the agent stops the tool loop after the model call that
  reaches it (stop reason `cost_limit`, a fixed reply in the agent's language); a run with the limit on an unpriced
  model is refused. `runtime.maxDailyEvaluationCostUsd` caps the project's estimated evaluation spend per UTC day:
  online scores are skipped (`daily_cost_budget`, `budget_unverifiable`), offline runs refused or stopped.
- Agent reply language (ADR-0024): `language` on the agent (`en` default, `pt-BR`). The model is asked to reply in
  it, and the platform's own replies use it: no evidence, blocked, withheld, step limit. A no-evidence reply is
  recognised in either language.
- Judge `judge-v2` (ADR-0025): the previous exchange of the session as context, what the agent did given to the
  faithfulness judge, and a failed rubric gives a reason from a closed list, shown in the report.
- The answering model judges only when no judge is set (ADR-0023). A judge set to the answering model (its model
  filled in, or the answering node wired to the judge port) is refused: online scoring off with the reason, offline
  runs needing a judge refused. With no judge set, the answering model judges and every score says **self-judged**
  (`selfJudged` on the runtime status, scores, offline runs; migration 0008 `eval_scores.self_judged`; CLI, Run panel,
  *Evaluate*).
- Estimated cost (ADR-0022, BACKLOG M4-1): a dated price table from the providers' official pages (OpenAI, Gemini,
  Anthropic; version 2026-12-08, standard tier, long-context tiers, validity windows) and the estimate of each run's
  model calls and each judge score, stored with the table version (migration 0007, `runs.cost_usd`, `runs.cost_note`,
  `eval_scores.cost_usd`). Shown on the invoke response, run detail and list, the online summary (`runs.cost`,
  `judgeCost`, with `partialUsd` when older items lack one), the offline summary and CLI, the Run panel and
  *Evaluate*. Unpriced models have no cost and say why; embeddings, tool servers and infrastructure are not included.

- Judged metrics and online evaluation (ADR-0021, BACKLOG M4-1): the design's `evaluator.bundle` node now runs
  (experimental), with a judge model on its judge port. Metrics `faithfulness@1` (supported claims / claims, against
  the passages and tool results the model was given), `answer_relevance@1` and `task_success@1` (a turn's `rubric`,
  now accepted in datasets), prompt `judge-v1`, JSON replies parsed strictly (off-shape: failed, never guessed).
  Online: deterministic sampling by run id at `sampleRate` with the inclusion probability stored, scoring after the
  response through a bounded in-memory queue, a daily judge-call cap per project, skipped / failed with reason codes,
  no duplicate scoring, interrupted scores marked at startup; the content is never persisted. Offline: `judgedMetrics`
  on a run (CLI `--judge-metric`), one frozen judge per run with its provenance, gate policies on `faithfulness`,
  `answerRelevance`, `taskSuccess`. Scores on the run (`scores` in run detail), `GET /api/v1/stacks/{id}/eval/online`,
  the Run panel and *Evaluate → Real requests*, and on the trace as `evaluation {metric}` spans with the GenAI event
  `gen_ai.evaluation.result`. Runs record their `source` (request or eval). Migration 0006.
- Run traces exported as OpenTelemetry over OTLP/HTTP (ADR-0019, BACKLOG M4-3): one trace per run built from its
  recorded steps (GenAI semantic conventions: `invoke_agent`, `chat`, `execute_tool`, `retrieval`, `embeddings`);
  trace id = run id (`traceId` in the invoke response and run detail), the API log's `X-Request-ID` on the root span;
  attributes from an allowlist only (no question, answer, prompt, tool argument or result, session id, principal or
  provider message). Off unless `IAKARE_OTEL_ENDPOINT` is set; `IAKARE_OTEL_HEADERS` for auth (e.g. Langfuse);
  Compose profile `tracing` with Jaeger 2.23.0; guide `docs/telemetry.md`. OpenTelemetry Python 1.46.1 (Apache-2.0).
- Offline evaluation of agents (ADR-0018, BACKLOG M4-5..M4-9), generic for any agent with tools: JSONL datasets of
  scripted conversations (user turns, Confirm/Decline decisions, session values, a fixed clock per case), versioned and
  validated per line; deterministic checks per turn (tools called and not called, arguments as a subset, the write
  proposed or none, the action's outcome, answer text, citations, stop reason, step and tool-call counts) plus the
  platform invariant "no write without the user's confirmation"; a judged rubric is refused as unsupported. Runs on one
  or more saved versions (other stacks of the same project too) with repetitions, through the same serving code as a
  real request, as a resumable worker job. Isolation: per-toolkit evaluation URL; writes run only against toolkits
  declared as a sandbox, otherwise they are simulated; a sandbox reset tool before each case; a new session per case,
  deleted afterwards. Report: cases and checks passed with denominators, unstable cases, provider errors by code,
  latency p50/p95, tokens, paired bootstrap difference between versions. Gate policies (pass / fail / insufficient;
  missing evidence never passes), `iakare eval` / `iakare gate` (exit 0/1/2, JUnit XML), API under
  `/api/v1/stacks/{id}/eval`, an Evaluate section in the Run panel, migration 0005, guide `docs/evaluation.md`.
- Booking example: `BOOKING_SANDBOX=1` adds `sandbox_reset` (clears bookings, sets the clock); reference dataset in
  `examples/booking-mcp/eval/` (9 cases).
- MCP toolkit over Streamable HTTP with the official SDK (`mcp` 2.3.0, ADR-0012): discovery
  (`POST /api/v1/connections/tools`, effect and schema hash per tool), allowlist + denylist, writes and undeclared
  effects refused, schema pinning, argument validation and budgets before any network call, bounded and sanitized
  results, optional bearer credential by reference. `toolkit.mcp-http` is now executable (experimental).
- Bounded agent loop: tool calling for OpenAI/compatible (incl. Ollama), Anthropic and Gemini; step, tool-call and
  deadline limits with a typed `stopReason`; refusals and tool errors returned to the model as data; `tool` events in
  the stream; `toolCalls` in the invoke result; spans without arguments or results.
- Demo MCP server `apps/mcp-demo` (fictional orders: read-only `get_order_status`, destructive `cancel_order` that is
  always refused) in Compose; `IAKARE_DEMO_MCP_URL` prefills support-agent designs, which now run (Lean).
- Inspector **Discover tools**: allow read-only tools and pin their schema hash; write tools shown as blocked. The Run
  panel lists tool calls live and in the result.
- CI Compose smoke test discovers the demo server's tools over the network.
- Deterministic guardrails (ADR-0013), now executable (experimental): `security.input` (size limit, prompt-injection
  signals in flag or block mode, optional PII redaction of the question, passages and tool results before they reach a
  provider) and `security.output` (answers withheld without a valid citation or successful tool call; PII redaction of
  the answer and citations). Placement is checked at compile time; `guardrails` records and `guardrail.*` spans in
  the result; the Run panel explains flags, blocks, redactions and withheld answers. Wizard Balanced and Robust
  designs now run.

- LLM-assisted wizard (ADR-0014): describe the application in your own words and a planner model fills the wizard
  answers (`POST /api/v1/wizard/interpret`). Gemini by default; OpenAI, Anthropic, an OpenAI-compatible endpoint, the
  local model server or keyword rules only. Closed JSON contract validated in code, one repair, keyword fallback with
  the reason, disagreement check against the keywords, JSON mode where the provider has one (`ChatRequest.json_output`),
  consent before a hosted planner sees the description, nothing stored. Answers stay editable; the planner's template
  suggestions are labelled on the candidate cards.
- Planner adjustments (ADR-0015): the planner may tailor each suggested template — add guardrails, drop memory,
  switch quality monitoring or a release gate, and change allowlisted settings (limits, chunking, retrieval depth,
  page limit, sampling rate, metrics, gate threshold, temperature). Each change is checked against the component
  schema and the protection rules, refused ones are listed with the reason, and the design is reverted if it no
  longer validates. Cards show a "Tailored by <model>" diff (before → after, why); one checkbox compares with the
  plain templates. Prompt `wizard-interpret@2`.
- Planner consensus, cache and limits (ADR-0016): hosted planners are sampled 3 times and every answer, template,
  feature and setting is voted separately; without a majority nothing from the planner is used for that item (the
  keyword rules or the user decide), and numeric values proposed by three samples take the median. Temperature 0
  is sent only where the provider honours it. Interpretations are cached in memory for 24 h ("Ask the planner
  again" skips it), identical requests in progress share one call, and calls per minute and tokens per day are
  capped (`IAKARE_PLANNER_*`). The UI shows the votes. Applied adjustments are recorded in
  `provenance.tailoredBy` / `provenance.adjustments`. `examples/planner-eval` measures accuracy and stability.
- Write tools with confirmation (ADR-0017): a write tool allowed in `confirmTools` is not executed when the model
  calls it; a pending action bound to the session, the exact arguments and the schema hash waits (default 10 min)
  for the user's Confirm/Decline or an exact yes/no reply, is claimed atomically and runs once with its id as
  idempotency key. Invoke takes `decision` and returns `pendingAction` and `action`; the Run panel shows the
  pending action with Confirm and Decline, and the tool picker allows a write "with confirmation".
- `boundArguments` on `toolkit.mcp-http`: arguments filled from session values (`sessionValues` on invoke), the
  action id or the agent's time zone, hidden from the model. Session values and pending actions are stored per
  session (migration 0004), deleted with `DELETE /runtime/v1/apps/{id}/sessions/{sid}` and purged hourly
  (`IAKARE_SESSION_RETENTION_HOURS`). Session ids are generated by the server.
- Agent `instructions` (versioned with the revision, hash recorded as `instructionsHash`) and `timezone` (current
  local time in the prompt); `security.output.allowClarifyingQuestions`.
- Reference scenario `examples/booking-mcp`: a fictional nail salon MCP server (services, staff, opening hours;
  read tools `list_services`, `find_slots`, `my_bookings`; write tools `book`, `cancel` with idempotency keys and
  double-booking prevention), Compose profile `booking`, and the fictional FAQ `examples/docs/salon-faq.txt`.
- `IAKARE_EXTRA_ENDPOINT_PORTS` adds ports to the endpoint allowlist (addresses are still checked).
- `model.openai` accepts `reasoningEffort` (sent as `reasoning_effort`): OpenAI documents that some models, e.g.
  `gpt-6-luna`, call functions over Chat Completions only with `none` (read 2026-12-08).

### Changed
- The **More** menu's *Deploy — not available yet (M4)* item is now **Release…**, which opens the Run panel where a
  saved version is planned, approved and applied.
- Golden set prompt `golden-set@2` (ADR-0030 amendment): the generator is told the design's allowed tools and their
  server-reported descriptions, so a "negative" question is not one a tool answers; it asks for the number of
  answerable cases chosen, several per passage when there are few passages. Spreadsheet import errors name the
  column and the turn's row in plain words.
- Evaluation reports separate the agent's own deadline from provider errors (BACKLOG M4-11): `providerErrorRate` now
  counts only provider codes (rate limited, unavailable, provider timeout, exhausted), a timeout of the design's
  `deadlineMs` goes to the new `agentTimeoutRate`, and `errorRate` counts every failed turn. Policies on
  `providerErrorRate` no longer fail on an agent deadline or an internal error; use `errorRate` for the old meaning.
- `systemPromptRef` on the agent now blocks compilation with a reason instead of being ignored.
- A model call is retried once after a retryable failure (503, 429, timeout) when nothing was streamed yet.
- The Run panel keeps a conversation (history, New/Delete conversation, session values) and the question box
  sits below the latest answer.
- Answers render `**bold**` and `` `code` `` (as React elements, never as HTML) instead of showing the markers.
- Provider errors are diagnosable: the HTTP status, the provider's error code (e.g. `INVALID_ARGUMENT`,
  `invalid_request_error`), its request id and a sanitized message are kept on the failed span, in the `invoke failed`
  log line and in the error response; a retried model call records `attempts` and the first failure. The error response
  carries `runId`, `GET /api/v1/stacks/{id}/runs/{runId}` returns that run's steps, and the Run panel shows the steps of
  a failed run.
- Wizard: the planner's design adjustments are **off by default** (M3-12). The designs open as the plain
  templates, which are the same on every run; ticking the checkbox applies the adjustments a majority of samples agreed
  on. Decided from the live measurement in PROGRESS: answers 10/12 stable, tailored designs 5/12.
- Keyword rules read priority comparisons: "quality matters more than cost" is *quality*, not *cost*.
- PDFs whose text layer is nearly empty (under 200 characters per page on average, e.g. design exports made of images)
  are indexed with a visible **warning** on the document, and the page count now includes pages without text
  (migration 0003 adds `documents.warning`). Before, such a file showed "1 page · indexed" and answers silently found
  nothing.

### Fixed
- Local mode accepted any client that could reach the API. It now accepts loopback and the Compose network only
  (`IAKARE_COMPOSE_SUBNET`).
- The approver and author of a deployment plan were taken from the `X-Iakare-Principal` header, so any caller could
  name them. They are now the authenticated user.
- The home page listed only the first project's architectures, so a stack of another project opened only through
  its `#stack=` link. It now lists every project's architectures under the project name, and opening one switches to
  its project. The most recently updated come first, projects ordered by their newest architecture.
- The home page scrolled inside its centred column, so the scrollbar sat beside the content instead of at the
  window's edge. The page scrolls now, with a thin scrollbar in the theme's colours.
- An index version's chunk count only grew. Ingestion added to it and deleting a document subtracted nothing, so
  the IMDb index showed 458 chunks after two delete-and-upload rounds when it held 146. Deletes now subtract, and a
  re-ingested document replaces its own count.
- The Run panel offered *Save as vN* for unsaved design changes only after it was closed and opened again. It now
  reads the status again on every saved draft.
- Ingestion held SQLite's write lock while it called the embedding provider and the vector store, so concurrent
  uploads failed with `database is locked` (seen with 40 CSV uploads; one Qdrant call took 33 s). Parsing,
  embedding and every Qdrant call now run before the first database write.
- Text assertions (`answerContains`, `answerNotContains`) fold typographic quotes, primes and dashes to ASCII: a
  right answer written as "I’m Still Here" failed `answerContains: ["I'm Still Here"]`.
- The `#stack=<id>` deep link opens the stack's own project; the studio used to open only the first project.
- `chunker.recursive@0.2.0` (ADR-0033 amendment): version 0.1.0 left a Markdown heading as a chunk of its own when
  its section was longer than a chunk; retrieval ranked that chunk first and the answer found no data. 0.2.0 keeps a
  heading with the text after it. 0.1.0 is unchanged, so saved revisions keep their behaviour; the wizard, the
  templates and `examples/stack.yaml` use 0.2.0. To move a design, pick the new version in the chunker's strategy
  selector (settings are kept), save a revision and upload the documents again (a reindex does not re-chunk).
- The palette lists the latest version of each component; older versions still resolve saved designs.
- A second request in the same session (with session values) timed out at 30 s while online scoring was on: the
  request held SQLite's write lock from saving session values until its end, the scorer waited for it, and the
  request's commit then waited for the scorer. Session values are now committed before the model runs (and only when
  they change), and SQLite on disk uses WAL so a commit never waits for readers. The local database switches to WAL on
  the first connection (a back-up is advised; nothing is migrated).
- A short "não" to a proposal was withheld by the output check (no citation, no tool call), and when it was not, the
  model could propose the same action again in that turn. An applied decision now counts as grounding, and no write
  is proposed in the turn the user declines, unless the agent's `afterDecline` is `allowNewProposal` (ADR-0024).
- A repeated confirmation (an action already handled, expired or unknown) answered "I could not find this in the
  documents": the model was called and told to reply with the no-evidence sentence. It now gets a fixed reply in the
  agent's language without a model call, with stop reason `action_refused` (ADR-0024).
- Online scores stuck in `queued` with "database is locked" on SQLite: the scorer judged inside a write transaction
  while a request held the database. The judge now runs outside any write, the store is short and retried
  (`IAKARE_SQLITE_BUSY_TIMEOUT_S`, default 30 s), and a score that still cannot be stored, or an unexpected error, is
  marked `failed` with a reason instead of staying queued.
- Gemini calls late in a run failed with 400 `INVALID_ARGUMENT`: the SDK sent the run's remaining time as
  `X-Server-Timeout`, and the API rejects a deadline under 10 s ("Minimum allowed deadline is 10s", found with the new
  provider error details). The server deadline is now at least 10 s; the local timeout still ends the call in time.
- The Run panel could stay on "Running…" forever when the API stopped mid-run behind the dev proxy (the proxy kept the
  browser's request open). The stream now sends a heartbeat every 10 s and the client gives up after 45 s without data,
  with a clear error; a non-JSON 502 from the proxy now says the API is not reachable instead of showing "OK".

## 0.2.0, earlier in the cycle — M2: first runtime slice

### Added
- Local mode (no API key): Compose profile `local` with Ollama 0.40.21 and a one-shot model pull; settings
  `IAKARE_LOCAL_*`; `GET /api/v1/local-models` (probe, missing models); the wizard fills the configured server for
  self-hosted designs (chunks sized to the embedding window); Home card **Try it locally** and `#demo-local`.
  The SSRF allowlist gains only the configured local port. `embedding.provider` accepts `baseUrl`;
  `model.openai-compatible` accepts `reasoningEffort`.
- Streaming answers: `POST /runtime/v1/apps/{id}/invoke/stream` (server-sent events: `delta`, then `done` or `error`);
  Gemini (SDK stream), OpenAI and compatible servers (usage via `stream_options`, retried without it if rejected);
  the Run panel shows text as it is generated; nginx no longer buffers `/runtime/`.
- Playwright 1.65.2 browser test of the full local flow against the Compose local profile (`npm run e2e`, on demand; not a CI gate).
- Prettier 3.10.2 pinned and configured (140 columns) with `format:check` in CI.

### Fixed
- The save toast covered the Run panel's Ask button; toasts are now centered over the canvas.

### Added (earlier in this cycle)
- First live run against the Gemini API recorded in PROGRESS.md; `model.gemini` promoted to *implemented*. Demo GIF and
  fictional sample documents (`examples/docs`).
- Documented model defaults: an empty `modelId` on Gemini (chat `gemini-3.5-flash-lite`, embeddings
  `gemini-embedding-001`, checked against the official model pages on 2026-12-07) runs with that default instead of
  blocking. Manifests declare it in `constraints.fallbacks` (value, source URL, verification date); the design is never
  rewritten, validation reports `node.config_default` (info), the Run panel and inspector say which default will be
  used, and each run records the effective model. Providers without a documented default still block.
- The Run panel lists credentials before the first version is saved, at the top of the panel.
- `packages/runtime` (`iakare-runtime` 0.2.0): Gemini (google-genai 3.7.0), OpenAI, Anthropic and OpenAI-compatible
  adapters with a shared error contract; PDF/TXT parsing (pypdf 7.3.0), recursive chunker, Qdrant index with versioned
  collections behind an alias and mandatory ACL filter (qdrant-client 1.20.0); RAG with numbered citations; executor
  that compiles a saved revision into a serving plan and explains what cannot run.
- Encrypted, write-only secret store (ADR-0010) and SSRF guard for custom endpoints.
- Database job queue + in-process worker with bounded retries (ADR-0011); migration `0002_runtime` (reversible).
- Endpoints: secrets, model discovery, runtime status, knowledge base (upload, list, visibility, delete, retry,
  reindex), `POST /runtime/v1/apps/{id}/invoke`, run history (metadata only).
- Studio: **▶ Run** panel (readiness, credentials, knowledge base, ask with clickable citations and trace), "Pick model
  from provider", wizard cards say whether a design can run in this version.
- Compose: Qdrant v1.20.3 service; CI runs the Qdrant server test. ADR-0009, 0010, 0011.

### Changed
- 15 registry components are `experimental` + `executable` (none `implemented` yet).
- The one-click demo is now a runnable document Q&A assistant (Lean design).
- Fixed a latent import cycle between `iakare_core.composition` and `iakare_core.harness`.

## [0.1.0] — 2026-12-07 — First public version

### Added
- Apache-2.0 `LICENSE` and `NOTICE`; English `README.md` with screenshots, key decisions and AI-assisted development note.
- `CONTRIBUTING.md`, issue and pull request templates; private vulnerability reporting in `SECURITY.md`.
- Deep links: `#demo` opens the one-click demo, `#stack=<id>` opens an architecture.
- `docs/articles/deterministic-wizard.md` (draft article).
- ADR-0008.

### Changed
- Technical rename (ADR-0008): packages `iakare_core` / `iakare_api`, CLI `iakare`, env prefix `IAKARE_`, IR apiVersion
  `iakare-forge/v2alpha1`, Compose project `iakare`. `evalmesh.io/v2alpha1` documents and stored drafts still load and
  are rewritten under the new name; `evalmesh.io/v1alpha1` keeps its migration.
- PT-BR specifications moved to `docs/spec/`.

## Guided demo (wizard + simplified studio)

### Added
- Deterministic wizard (`evalmesh_core.planner.wizard`, ADR-0007): 3 questions → lean / balanced / robust candidates,
  each validated by the harness, with rationale, trade-offs, unknowns and data-egress flag. No LLM, no invented numbers.
- `POST /api/v1/wizard/recommendations` (stateless).
- Home screen: one-click demo (customer support assistant with RAG, MCP order lookup, quality monitoring), wizard,
  blank canvas, import, list of architectures.

### Changed
- Product renamed to **Iakare Forge** (UI, page title, API title, CLI help, docs). Technical identifiers
  (`evalmesh_*` packages, `evalmesh` CLI, `EVALMESH_*` env vars, `evalmesh.io` IR apiVersion) are unchanged.
- Studio decluttered: catalog hidden behind "Add component", side panel only when something is selected (or
  "Architecture settings"), secondary actions in a "More" menu, checks collapsed into a one-line status bar,
  minimap removed, banner explaining wizard-generated designs and yellow (pending) boxes.
- The app opens on the home screen instead of auto-creating an "untitled" architecture.

### Fixed
- Embedding node for Anthropic no longer gets an invalid `provider: null` (left unset → pending).

## M0 + M1

### Added
- Monorepo: `packages/core` (evalmesh_core), `apps/api` (FastAPI), `apps/web` (React + React Flow), `packages/schemas`, `infra/compose`.
- Architecture IR `evalmesh.io/v2alpha1` (Pydantic) with canonical JSON, semantic hash and content hash; v1alpha1 migration.
- Safe YAML/JSON import (no tags, aliases, duplicate keys; size/depth limits).
- Component Registry with 27 manifests (all `planned`, none executable) and 2 templates (Enterprise RAG, Agent with MCP toolkit).
- Plugin SDK contracts (typed results/errors, ExecutionContext, adapter Protocols).
- Structural harness: 31 versioned rules (graph, ports, types, edge kinds, cardinality, cycles, config schema, credentials,
  inline secrets, egress consent, subgraph mapping/bindings/depth, entrypoints, policies).
- Subgraph composition with deterministic flattening and qualified IDs.
- API: health live/ready, registry, projects, stacks (draft with If-Match, immutable revisions), import/export YAML/JSON,
  validations; RFC 9457 errors with correlation IDs; security headers; request size limit; audit events.
- Alembic migration 0001 (reversible).
- Studio: palette with search/status filter, templates, infinite canvas (zoom/pan/minimap/snap), typed handles,
  client-side connection checks, edge styles per kind + legend, schema-driven inspector, credential references,
  compatible-component suggestions, subgraph drill-down with breadcrumb, diagnostics panel with focus, undo/redo,
  local autosave, save/commit/import/export, conflict handling.
- CLI: `evalmesh validate | hash | migrate`.
- Docker Compose (PostgreSQL 17, API, Web/nginx), non-root images, health checks; GitHub Actions CI.
