# Iakare Forge

[![CI](https://github.com/vaziozio/iakare-forge/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/vaziozio/iakare-forge/actions/workflows/ci.yml) ![Status: experimental](https://img.shields.io/badge/status-experimental-orange) [![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

> 🧪 **Experimental — a portfolio project in continuous development.** It exists to reproduce and explore an idea, not
> as a finished product. Local use by default. A production package for your own infrastructure exists, but it has
> not yet run against a real identity provider or under load.

**Building an LLM or agentic application means wiring many hard pieces correctly: document ingestion, chunking,
embeddings, vector search with access control, a model gateway across providers, agents and tools, guardrails,
evaluation, secrets and deployment.** Iakare Forge explores how to abstract those steps into one validated, versioned
architecture: you describe what you want, get a design you can check and edit, and then run it.

The approach, in three layers:

1. **Describe** — a wizard (three questions) or a visual canvas produces an architecture made only of known components.
2. **Validate** — a structural harness checks types, connections, configuration, credentials and data egress before
   anything runs; unknowns stay visible instead of being guessed.
3. **Run** — a saved, immutable version executes with real providers: your documents are indexed, answers cite their
   sources and respect per-document access. What cannot run yet is listed, never faked.

![From a plain-words description to a cited answer: Gemini, sampled three times, fills the wizard answers (each 3/3) and, once its adjustments are ticked (they are off by default), tailors the Robust design (2 settings, 2/3 each); the design is saved as v1, HR uploads the salary bands as private and the travel policy for everyone, a question asked as hr-team is answered with a citation, and the same question asked as another employee never retrieves the private document](docs/assets/wizard-planner.gif)

<sub>One flow, recorded on 2026-12-08 against the live Gemini API (`gemini-3.5-flash-lite`, `gemini-embedding-001`) with
the two fictional sample documents from [`examples/docs`](examples/docs). Gemini is the planner, sampled three times and
voted item by item ([ADR-0016](docs/adr/0016-planner-consensus-cache-limits.md)); the designs come from deterministic
rules, and the model only fills the answers and proposes checked adjustments, applied only when you tick them. The run part (save, index, answer,
access control) was recorded right after the wizard part, on the same tailored design.</sub>

![A booking agent for a fictional nail salon: a policy question answered from the FAQ with a citation; a manicure booking looked up with list_services and find_slots, proposed and not executed until the customer replies "sim"; a cancellation proposed and confirmed with the Confirm button](docs/assets/booking-agent.gif)

<sub>Agent with actions ([ADR-0017](docs/adr/0017-confirmed-writes-and-session-state.md)), recorded on 2026-12-08 in the
Run panel against the live Gemini API (`gemini-3.5-flash-lite`) and the example MCP server
[`examples/booking-mcp`](examples/booking-mcp) (fictional salon, FAQ and customer). Writes wait for the customer's
confirmation; the phone is bound to the tools by the platform and never sent to the model. Gemini answered some
requests with 503 or 400 or went past the 30 s deadline during the recording; those questions were asked again.</sub>

> **Status: pre-alpha.** Design, validation and versioning work; **M2 adds a first
> runtime slice** — a saved design with a model, document ingestion and vector search really runs, answers cite your
> documents and respect per-document access lists — and **M3 adds agents with MCP tools**: the agent calls tools on a real MCP
> server; read tools run when allowlisted, and a write runs only after the user confirms that exact action. The Gemini adapter is verified against
> the live API (*implemented*); the other 22 runnable components are *experimental*, including deterministic
> input/output guardrails; agents can be evaluated offline on scripted conversations and online on a sample of real
> requests (the evaluator node runs, *experimental*), runs carry an estimated cost, and no infrastructure is provisioned. By default it runs in **local mode**: no login, and the API answers
> only this machine (and the Compose network). In **OIDC mode** people sign in to the studio with your identity
> provider and get roles per project, granted on a *Members* screen; applications call the runtime with application
> keys ([ADR-0032](docs/adr/0032-authentication-rbac-and-row-level-security.md), ADR-0051, ADR-0054). See
> [roadmap](#roadmap-and-next-steps).

## What works today

- **Guided wizard** — answer three questions (use case, data & model, priorities) and compare *Lean / Balanced / Robust*
  designs, each with rationale, trade-offs, open decisions and whether data leaves your network. Optionally describe
  the application in your own words: a planner model (Gemini by default, OpenAI, Anthropic, or your local model, with
  your consent) fills the answers as validated JSON, marking what was stated or inferred, and you review them first.
- **Visual editor** — React Flow canvas with typed ports: incompatible connections are rejected, edges are styled by kind
  (data, dependency, control, telemetry), subgraphs can be opened and edited, undo/redo, autosave.
- **Structural harness** — 33 versioned rules (types, cardinality, cycles, config schemas, credentials, inline secrets,
  egress consent…). Findings link to the offending component.
- **Architecture IR as source of truth** — one versioned schema (`iakare-forge/v2alpha1`) behind the canvas, the wizard,
  YAML import/export and the API. Layout changes never change the semantic hash.
- **Drafts and immutable revisions** — optimistic concurrency (`If-Match`), idempotent revisions keyed by semantic hash.
- **Secrets by reference only** — the IR stores `secret://…` references; inline keys are rejected at the API boundary.
- **Run a saved version (M2)** — paste your own API key once (encrypted, write-only), upload PDFs or text, ask questions:
  answers cite the retrieved passages (`[1]` → file and page), private documents are filtered per principal, and each
  run shows its trace. Answers stream in as they are generated. Gemini, OpenAI, Anthropic or any OpenAI-compatible
  server; model IDs come from the provider's own list or a documented default, never guessed.
- **Your own parser as a service** — `parser.http` sends each upload to a parser service you run (contract parse@1,
  [ADR-0033](docs/adr/0033-parser-services-over-http.md)) and indexes the pages it returns; the example
  [`examples/imdb-parser`](examples/imdb-parser) turns a year of IMDb ratings (CSV) into sections a model can cite.
  The chunker inspector lists the chunking strategies, the planned ones marked "coming".
- **Local mode, no API key** — an optional Compose profile runs a local model server (Ollama) with small open models
  (`qwen3:1.7b`, `all-minilm:22m`, Apache-2.0). The wizard fills them in and the whole flow runs on your machine.
- **A coding agent can read the Forge** — an MCP server for Claude Code and similar: components, designs, validation,
  runs and evaluation gates. It changes nothing ([guide](docs/integrations/forge-mcp.md), ADR-0060).
- **Agents with MCP tools (M3)** — a support agent calls tools on an MCP server over Streamable HTTP (official SDK).
  *Discover tools* lists what the server offers; you allow tools and their schema is pinned. Unknown tools, invalid
  arguments and spent budgets are refused before the network; step, tool-call and time limits stop loops; tool calls
  show live in the Run panel. **Writes wait for the user**: a write the model chooses becomes a pending action bound to
  its exact arguments, and runs once only after Confirm or a “yes” (ADR-0017). Values such as the customer's phone
  are bound to tool arguments without passing through the model. After a "no" the agent asks before proposing again
  (or, if the design says so, may offer another write in that turn), and a repeated confirmation gets a fixed reply instead of a model call. The agent's reply language (`en` or
  `pt-BR`) also sets the platform's own replies (ADR-0024). Two example MCP servers with fictional data ship in
  Compose: orders (read-only) and a nail-salon booking service (`examples/booking-mcp`).
- **Evaluate an agent before trusting a change (M4, offline)** — upload a JSONL dataset of scripted conversations and
  check what the agent *did* on each turn: which tools it called and with which arguments, which write it proposed,
  whether it ran after the confirmation, and that no write ever ran without one. Compare versions (or models) with
  repetitions, read pass rates with their denominators and unstable cases, and gate CI with `iakare eval … --wait`
  (exit codes, JUnit). Writes go only to a toolkit you declare as a sandbox; otherwise they are simulated
  ([guide](docs/evaluation.md), ADR-0018). A judge model from your design adds faithfulness, relevance and rubric
  scores, offline and on a sample of real requests after the answer is sent, each with its judge and prompt version
  (ADR-0021). The judge sees the previous turn as context, and a failed rubric says why from a closed list
  (ADR-0025). A judge set to the answering model is refused; with no judge set, the answering model judges and every
  score says *self-judged* (ADR-0023).
- **Estimated cost (M4)** — every run, judge score and evaluation shows its cost from provider-reported tokens and a
  dated price table read from the official OpenAI, Gemini and Anthropic pages (long-context tiers, validity windows).
  It is stored with the table version and labelled as an estimate. Unpriced models (local, custom endpoints) say why
  instead of guessing, and a total is shown only when every part has an estimate (ADR-0022).
- **Runs view (M4)** — beside *Run*, a dashboard of the stack's stored run numbers per UTC day (volume, failures,
  latency p95, estimated cost) with totals, judge coverage and quality per version and model, and the run table with
  filters, paging and each run's steps and trace id (a link to Jaeger or another UI with `IAKARE_TRACE_UI_URL`).
  Real requests and evaluation turns are never mixed; an empty day stays empty (ADR-0027).
- **Wizard files (M3)** — give the wizard your requirements or sample documents (PDF, text, Markdown, CSV, JSON).
  They are read on this server and dropped: you see their shape (length, headings, tables, language, personal-data
  patterns) and a chunking suggestion with its reason, applied to the designs as a checked change. A file's text
  goes to a model only if you add it to the description (ADR-0031).
- **Golden set (M4)** — *Evaluate → Golden set…* drafts test questions from passages of the documents you select
  (with your consent for a hosted model). The platform, not the model, sets the labels: which document answers,
  who may read it, the access-denied and out-of-scope cases. You review, edit and save them as a dataset version,
  and import or export CSV, Excel or JSON (ADR-0030).
- **Plan, approve, release (M4)** — *Plan release* lists what a saved version needs (model, embeddings, vector
  store, MCP tools with pinned schemas, credentials), what changes, who receives data and the limits, with a hash.
  Typing that hash approves it; apply checks every dependency for real and only then makes the version the
  release that answers requests naming no version. Nothing is created or deleted; going back is a new plan
  (ADR-0028). CLI: `iakare plan`, `iakare apply --plan ID --hash H`, `iakare verify`. A project's **release policy**
  sets the checks a version must pass (for example `passRate>=0.97@20`): the plan carries the version's latest
  evaluation on a reviewed golden set and blocks the approval without passing, fresh evidence. The policy may only
  warn instead, and a project admin may override it with a written reason, recorded in the plan and the audit log
  (ADR-0046).
- **Quality per project** — one screen shows every golden set with all its versions (who saved each one and who
  reviewed each case, recorded by the server), every evaluation with each case passed or failed and why, and what each release relied on. Old
  versions are never deleted: a project admin sets one aside, and it stops counting for new evaluations and releases
  (ADR-0048). Evaluations keep only verdicts by default; a project admin can opt in to keep the answers for a few
  days, redacted and sealed, to read why a case failed (ADR-0050). People can then vote each answer up or down, and the
  screen shows how often they agree with the checks and the judge; votes never change the gate (ADR-0061).
- **Use released apps from your own systems** — `GET /runtime/v1/apps` lists the released apps a caller may run, with
  the session values each one needs (read from the design) and its invoke URL (ADR-0047). The example
  [`examples/integration-app`](examples/integration-app) is a company chat outside the Forge built on it: a newly
  released app shows up in its menu without a code change, and a side panel shows each answer's sources, tools and
  cost. It calls the Forge with application keys, one per app (ADR-0051).
- **Retrieval beyond dense search** — `retrieval.hybrid` adds BM25 lexical search fused in Qdrant, an optional
  cross-encoder reranker you run (`reranker.tei`) and MMR (ADR-0038). An agent can fall back to another model on a
  timeout, 429 or 5xx, within its deadline and budget (ADR-0039).
- **Long-term customer memory** — the agent proposes a fact about the customer, stored only after the customer
  confirms, sealed at rest, with an expiry and erasure; the design decides which identifiers a fact may hold
  (ADR-0041, ADR-0043).
- **Monthly cost budgets** — per tenant, project and design, nested: block (fail closed when a price is unknown) or
  only alert, with threshold and forecast alerts and the month's cost drivers (ADR-0045). Alerts are shown in the
  studio and the API; they are not sent anywhere yet.
- **Version history** — every saved version with a semantic diff against another (ADR-0035).
- **Sign-in, roles and tenants (M5)** — in OIDC mode people sign in to the studio through the API, which keeps the
  session on the server and gives the browser only an HttpOnly cookie (ADR-0054). Roles (viewer, editor, operator,
  admin) are per project or for every project; an admin grants and removes them on the *Members* screen (ADR-0055),
  and a person in several tenants switches between them (ADR-0056). On PostgreSQL, row-level security keeps tenants
  apart in the database itself (ADR-0032). *Ask as* is recorded in the run and the audit log (ADR-0052).
- **Run traces in your observability stack (M4)** — set `IAKARE_OTEL_ENDPOINT` and every run is exported over OTLP
  with the same steps as the Run panel (GenAI semantic conventions, trace id = run id), to Jaeger (Compose profile
  `tracing`), Langfuse or any collector. Counts, names and codes only: no question, answer or tool data
  ([guide](docs/telemetry.md), ADR-0019).

![Editor with a wizard-generated support assistant](docs/media/editor.png)

## Quick start

```bash
cp .env.example .env    # set POSTGRES_PASSWORD and IAKARE_SECRETS_MASTER_KEY (see the comments; local only)
docker compose --env-file .env -f infra/compose/docker-compose.yml up --build -d --wait
```

Open http://127.0.0.1:8080 and click **Try the demo** (or go straight to http://127.0.0.1:8080/#demo). Running the demo
needs your own Gemini API key — steps in [getting-started](docs/getting-started.md#demo-in-five-minutes-needs-your-own-gemini-api-key).

**No API key? Run everything locally** (downloads ~3.2 GB for the model server image and ~1.5 GB of models, once; CPU is
enough, answers take a few seconds):

```bash
# in .env:  IAKARE_LOCAL_MODEL_URL=http://ollama:11434/v1
docker compose --env-file .env -f infra/compose/docker-compose.yml --profile local up --build -d --wait
docker compose --env-file .env -f infra/compose/docker-compose.yml --profile local run --rm ollama-pull
```

Then **Try it locally — no API key** on the home page (or http://127.0.0.1:8080/#demo-local). Local development
without Docker: [docs/getting-started.md](docs/getting-started.md).

**On your own infrastructure:** [docs/runbooks/install.md](docs/runbooks/install.md) (`infra/production`).
- Sign-in with your OIDC provider, your PostgreSQL and Qdrant (or bundled ones), and TLS.
- A preflight that refuses an unsafe configuration.
- The studio signs in with your provider (ADR-0054). Applications use application keys, and API clients use tokens.

## How it is built

```
apps/web        React 19 + React Flow + zustand      editor, wizard, diagnostics
apps/api        FastAPI + SQLAlchemy + Alembic       projects, drafts, revisions, validation, wizard, runtime API, jobs
packages/core   pure Python (Pydantic)               IR, registry, composition, harness, planner, plugin contracts
packages/runtime adapters + executor                 model providers, ingestion, Qdrant with ACL, RAG, MCP tools, agent loop
apps/mcp-demo   MCP server (official SDK)            read-only demo tools over fictional data
apps/forge-mcp  MCP server of the Forge itself       a coding agent reads designs, runs, evaluations and validates
packages/schemas JSON Schemas generated from the IR  contract for external tools
examples        MCP servers, parser, integration app  fictional data, used by the demos and tests
infra           Compose (local), production package  infra/compose, infra/production
```

A modular monolith with a framework-free core: the same validation runs in the API, the CLI (`iakare validate`) and CI.
Details in [docs/architecture/overview.md](docs/architecture/overview.md).

### Key engineering decisions

| Decision | Why | ADR |
|---|---|---|
| Canonical JSON + semantic hash that ignores layout and identity | Moving a box or re-importing a file must not create a "new" architecture | [0002](docs/adr/0002-ir-v2-canonical-hash.md) |
| Subgraph instances carry their own graph | Templates can evolve without silently changing existing designs | [0004](docs/adr/0004-subgraph-representation.md) |
| Registry manifests as data, with status gating | The catalog cannot claim integrations that do not exist | [0005](docs/adr/0005-component-status-and-registry.md) |
| Wizard is rule-based before it is LLM-based | Recommendations must be reproducible and pass the same harness; an LLM may suggest, never decide | [0007](docs/adr/0007-deterministic-wizard.md) |
| The planner model interprets, the rules compose | It fills typed answers as validated JSON (one repair, keyword fallback); it cannot add components or permissions | [0014](docs/adr/0014-llm-assisted-wizard.md) |
| Planner answers are voted, cached and capped | 3 samples voted item by item (no majority: the user chooses); temperature 0 only where honoured; identical requests reuse one answer; calls and tokens capped | [0016](docs/adr/0016-planner-consensus-cache-limits.md) |
| The planner tailors, never authors | Optional parts and allowlisted settings only, each schema-checked; protections only tighten; shown as a diff | [0015](docs/adr/0015-planner-adjustments.md) |
| Writes wait for the user's yes | A write tool chosen by the model becomes a pending action bound to the exact arguments; only the user's confirmation runs it, once | [0017](docs/adr/0017-confirmed-writes-and-session-state.md) |
| Product rename keeps legacy documents readable | Stored designs and exports must survive a rename | [0008](docs/adr/0008-rename-iakare-forge.md) |
| Run only immutable revisions; explain what cannot run | A run must be reproducible, and the UI must never imply that a design-only box executed | [0009](docs/adr/0009-m2-runtime-slice.md) |
| Write-only envelope-encrypted secrets | Keys never return to the browser, logs or exports | [0010](docs/adr/0010-secret-backend.md) |
| Job queue in the database, no Redis yet | Upload and job commit atomically; one less service for a local studio | [0011](docs/adr/0011-job-queue-without-redis.md) |
| MCP tools run only if allowlisted *and* declared read-only; checks happen before the network | Server annotations can restrict, never grant; a model cannot talk its way into a write | [0012](docs/adr/0012-mcp-toolkit-and-agent-loop.md) |
| Agents are evaluated on what they *did*, writes only in a declared sandbox | Behaviour (tools, arguments, confirmations) is checked deterministically; missing evidence never passes a gate | [0018](docs/adr/0018-offline-agent-evaluation.md) |
| A judge is a model of the design, scoring after the answer, content never stored | Quality signals without slowing or changing a run, with judge and prompt version on every score | [0021](docs/adr/0021-judged-and-online-evaluation.md) |
| Cost from a dated, versioned price table, all-or-nothing | An estimate must say which prices it used and never fill a gap with a guess | [0022](docs/adr/0022-estimated-cost-from-dated-prices.md) |
| A model judges its own answers only when no judge is set, and says so | Self-judging favours its own answers; refused when chosen, labelled when it is the fallback | [0023](docs/adr/0023-judge-fallback-to-the-answering-model.md) |
| A release changes only which version answers; approval names the plan hash | Apply must be explicit and bound to what was shown; a plan that changed is invalidated, never applied | [0028](docs/adr/0028-deployment-plan-approval-and-local-release.md) |
| The wizard reads files locally and suggests chunking by rules; file text reaches a model only through the description | Files may be private, and a chunk size is a rule of thumb, not a measured result | [0031](docs/adr/0031-wizard-files-local-profile-and-chunking.md) |
| Generated test cases get their labels from construction, and stay "not reviewed" until a person checks them | A model must not decide what is true about the documents or who may read them | [0030](docs/adr/0030-golden-set-generation-review-and-files.md) |
| Retrieval metrics only where the dataset has labels | No ground truth is inferred; a design without retrieval is skipped, never scored zero | [0029](docs/adr/0029-label-based-retrieval-metrics.md) |
| Tenants apart in the database, not only in queries | PostgreSQL row-level security for a non-owner role; a missed filter returns nothing instead of another tenant's rows | [0032](docs/adr/0032-authentication-rbac-and-row-level-security.md) |
| Applications get their own keys, shown once and stored as a hash | A leaked key opens one app, is revoked alone and never names an end user unless allowed | [0051](docs/adr/0051-application-keys.md) |
| The API signs the studio in (Backend-for-Frontend) and keeps no provider token | RFC 10017's recommended pattern: page scripts cannot read the session or any token | [0054](docs/adr/0054-studio-browser-sign-in.md) |

All decisions: [docs/adr](docs/adr/README.md).

## Quality

Lint (ruff, eslint, Prettier), strict typing (mypy, tsc), 830+ Python tests (unit, provider contract fixtures including
streaming, ACL against an in-memory and a real Qdrant, API end-to-end with test-only fake providers, migrations on
SQLite and PostgreSQL), frontend tests, schema drift check, secret scanning (gitleaks) and dependency audits — see
[.github/workflows/ci.yml](.github/workflows/ci.yml). A **Playwright browser test of the whole flow on the local model
profile** (wizard → saved version → upload → indexed → cited answer → release plan, real Ollama, no key) and a **studio test that
needs no model** (import → edit → undo/redo → save → validate → export → version, about 2 seconds) run on demand,
outside CI (see [docs/getting-started.md](docs/getting-started.md)). CI runs on every push to `main`; detailed local results are recorded in [PROGRESS.md](PROGRESS.md).

## Your keys, your data

Iakare Forge is software you run yourself, not a service: there is no Iakare server, account or telemetry.

- **Bring your own key.** Each person who runs it uses their own provider key. It is stored encrypted in *their*
  database with *their* master key (`IAKARE_SECRETS_MASTER_KEY`), is write-only from the UI and never appears in logs,
  exports or YAML. Nobody else's key is needed to try the project.
- **Data goes only where the design says.** Documents stay in your database and your Qdrant. A design that uses a
  hosted model sends the question and the retrieved passages to that provider, under your own account; the wizard and
  the canvas mark it as *Data sent to provider*. With a self-hosted (OpenAI-compatible) model, nothing leaves your machine.
- **Runs keep metadata only** (latency, token counts, estimated cost, number of citations, judge scores), never the
  question, the answer or document text. Content is stored only where you turn it on:
  - conversation memory, when the design includes a memory component;
  - customer facts, after the customer confirms each one (long-term memory, sealed);
  - evaluation answers, when a project admin opts in (redacted, sealed, expiring, ADR-0050);
  - question and answer in Langfuse, with `IAKARE_LANGFUSE_CONTENT=redacted` (ADR-0040).
- **Access is per document.** In local mode the principal ("Ask as") is whatever you type; with OIDC it is the
  signed-in user, and only editors may ask as someone else, which is recorded on the run and in the audit log.

## Roadmap and next steps

| Milestone | Scope | Status |
|---|---|---|
| M0 | Monorepo, IR, registry, persistence, CI | done |
| M1 | Visual studio, import/export, subgraphs, diagnostics | done |
| Demo | Guided wizard (deterministic) + simplified studio | done |
| M2 | Model adapters, ingestion, vector search with ACL, answers with citations | done (experimental) |
| M2.5 | Fully local mode, browser tests, streaming, release hardening | in progress |
| M3 | MCP tools, agent with tools, guardrails, LLM-assisted wizard | done (experimental) |
| M4 | Traces, evaluation, CI quality gate, plan/apply | in progress (traces, evaluation, judge, cost, gate, local release and release policy done; judge calibration, embedding cost and debug capture open) |
| M5 | Login, roles, multi-tenant isolation | in progress (tenant isolation in the database, OIDC tokens and roles, application keys, browser sign-in, members screen, tenant switch, production package and a rate limit shared between replicas done; a live run with a real identity provider and an external KMS open) |

**Next (M2.5 — make it easy and private to try)**
- [x] Record a run against the live Gemini API and promote the verified adapter (`model.gemini`) to *implemented*.
- [ ] Live runs for OpenAI, Anthropic and OpenAI-compatible endpoints before promoting them (OpenAI exercised live on
      the booking scenario on 2026-12-08; promotion pending).
- [x] Fully local profile: Ollama 0.40.21 in Compose (`--profile local`), OpenAI-compatible chat and embeddings, so the
      demo runs with **no API key and no data leaving the machine**.
- [x] Browser end-to-end test (Playwright): wizard → run panel → upload → ask, against the local profile (run on demand).
- [x] Streaming answers (server-sent events) for Gemini, OpenAI and compatible servers.
- [x] GIF of a cited answer; CI badge.
- [x] Re-chunk on reindex when the chunker settings change.
- [ ] A hosted, read-only demo. Sign-in now exists (ADR-0054); nothing is hosted.
- [ ] Close the DNS-rebinding window for custom endpoints (pin the resolved address per request).

**M3 — agents that act, safely**
- [x] MCP toolkit over Streamable HTTP (official SDK), tool allowlist, writes denied by default, a demo read-only server.
- [x] Write tools with the user's confirmation, bound arguments, session state, agent instructions, time zone and reply language;
      a booking reference scenario run live (ADR-0017).
- [x] Bounded agent loop with tools (step, tool-call and time limits) — unblocks the *support agent* designs.
- [x] Input/output guardrails, including PII redaction before data is sent to a hosted model — unblocks *Balanced* and *Robust*.
- [x] Design-owned injection checks, also on retrieved passages and tool results (ADR-0044).
- [x] Hybrid retrieval, reranking and MMR (ADR-0038); model fallback (ADR-0039).
- [x] Long-term customer memory with confirmation, sealed facts and erasure (ADR-0041, ADR-0043).
- [x] LLM-assisted wizard (Gemini by default; OpenAI, Anthropic or a custom endpoint): structured JSON only, validated by
      the same harness, rule-based wizard kept as fallback and baseline. Private documents are never sent without consent.

**M4 — measure before trusting**
- [x] OpenTelemetry traces (OTLP) for every run, no payload, Jaeger profile, optional Langfuse export (ADR-0019).
- [x] Offline evaluation of agents: versioned datasets of scripted conversations, deterministic behaviour checks,
      sandboxed writes, version comparison with repetitions (ADR-0018).
- [x] CI quality gate (`iakare eval --wait` / `iakare gate`, exit codes + JUnit) with policies such as "no write without
      confirmation".
- [x] Judged metrics (faithfulness, answer relevance, rubric task success) and sampled online evaluation, with scores
      on the run and the trace (ADR-0021).
- [x] Estimated cost from a dated price table on runs, judge scores and evaluations (ADR-0022).
- [x] Independent judge by default: the answering model judges only when no judge is set, labelled self-judged
      (ADR-0023); the judge sees the previous turn and a failed rubric gives its reason (ADR-0025).
- [x] Cost budgets enforced: `maxCostUsd` per run and a daily evaluation budget, failing closed on unpriced models
      (ADR-0026).
- [x] Runs view: dashboard per day and per version and model, run table with filters and steps (ADR-0027).
- [x] Evaluation reports separate the agent's own deadline from provider errors (M4-11).
- [ ] Embedding cost in the estimates.
- [x] Label-based recall@k, MRR, nDCG@k and exact match on labelled evaluation cases (ADR-0029).
- [x] Deployment plan with a hash, approval bound to that hash, local apply and verify of a release (ADR-0028).
- [x] Release policy per project: a passing, fresh evaluation on a reviewed golden set gates the release (ADR-0046).
- [x] Runtime app catalog for channels, with an example integration app outside the Forge (ADR-0047).
- [x] Quality screen per project; golden-set versions set aside instead of deleted (ADR-0048).
- [x] The server records who reviewed each golden-set case (ADR-0049).
- [x] Evaluation answers kept per project, opt-in, redacted, sealed and expiring (ADR-0050).
- [x] Votes from people on evaluation answers, compared with the checks and the judge (ADR-0061), and on real requests
  from the test chat and client apps (ADR-0062).
- [x] Monthly cost budgets per tenant, project and design (ADR-0045).
- [x] Langfuse export with scores; content only opt-in and redacted (ADR-0040).
- [ ] Budget alerts delivered to a channel (webhook or e-mail); today they are shown in the studio only.
- [ ] Judge calibration and human review sampling.

**M5 and later**
- [x] Database-level tenant isolation (PostgreSQL row-level security) (ADR-0032).
- [x] OIDC tokens and roles per project in the API; audit records who acted and how (ADR-0032).
- [x] Application keys for `/runtime/v1` (ADR-0051).
- [x] Conversations bound to their caller; *Ask as* recorded as impersonation (ADR-0052).
- [x] Production package for your own infrastructure: migrate job, OIDC, TLS, external or bundled databases, preflight (ADR-0053).
- [x] Studio sign-in in the browser: the API as Backend-for-Frontend (ADR-0054).
- [x] Members screen: roles granted and removed in the studio (ADR-0055).
- [x] Tenant switch in the studio (ADR-0056).
- [ ] A live run against a real identity provider, recorded in PROGRESS (M5-A5).
- [x] Application keys' rate limit shared between API replicas, in the database (ADR-0057).
- [ ] External KMS.
- [ ] Load tests with published, reproducible results; infrastructure as code (OpenTofu); component marketplace.

Details: [BACKLOG.md](BACKLOG.md) · Known limitations: [KNOWN_ISSUES.md](KNOWN_ISSUES.md) · Security: [SECURITY.md](SECURITY.md)

## How this project is developed

Iakare Forge is built by Douglas Silva **with an AI coding agent** (Claude Code). The author wrote the product
specification ([docs/spec](docs/spec/README.md), in Portuguese) and the non-negotiable engineering rules
([AGENTS.md](AGENTS.md)): IR as the single source of truth, no mocks presented as real, no invented metrics, secrets by
reference only, apply only with explicit approval. The agent implements against those rules; the author reviews,
tests and decides. Commits co-authored by the agent say so in their trailer.

## License

[Apache-2.0](LICENSE). Technical identifiers that predate the rename (`evalmesh.io/*` apiVersions) are still accepted
on import.
