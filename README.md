# Iakare Forge

**Design AI applications as validated, versioned architectures — visually or from three questions.**

Iakare Forge is an open-source, self-hosted studio for AI engineering. You describe what you want to build
(a chat assistant, document Q&A, a support agent with tools), and it produces an architecture — RAG pipeline, agent,
MCP tools, guardrails, evaluation loop — that you can edit on a canvas, check against structural rules, export as YAML
and version like code.

![Wizard: three validated designs to choose from](docs/media/wizard-designs.png)

> **Status: pre-alpha (v0.1).** Design, validation and versioning work end to end. **Nothing executes yet**: no model is
> called and no infrastructure is provisioned. Every component is marked *planned* until a tested adapter exists —
> see [roadmap](#roadmap).

## What works today

- **Guided wizard** — answer three questions (use case, data & model, priorities) and compare *Lean / Balanced / Robust*
  designs, each with rationale, trade-offs, open decisions and whether data leaves your network.
- **Visual editor** — React Flow canvas with typed ports: incompatible connections are rejected, edges are styled by kind
  (data, dependency, control, telemetry), subgraphs can be opened and edited, undo/redo, autosave.
- **Structural harness** — 31 versioned rules (types, cardinality, cycles, config schemas, credentials, inline secrets,
  egress consent…). Findings link to the offending component.
- **Architecture IR as source of truth** — one versioned schema (`iakare-forge/v2alpha1`) behind the canvas, the wizard,
  YAML import/export and the API. Layout changes never change the semantic hash.
- **Drafts and immutable revisions** — optimistic concurrency (`If-Match`), idempotent revisions keyed by semantic hash.
- **Secrets by reference only** — the IR stores `secret://…` references; inline keys are rejected at the API boundary.

![Editor with a wizard-generated support assistant](docs/media/editor.png)

## Quick start

```bash
cp .env.example .env    # set POSTGRES_PASSWORD (local only)
docker compose --env-file .env -f infra/compose/docker-compose.yml up --build -d --wait
```

Open http://127.0.0.1:8080 and click **Try the demo** (or go straight to http://127.0.0.1:8080/#demo).
Local development without Docker: [docs/getting-started.md](docs/getting-started.md).

## How it is built

```
apps/web        React 19 + React Flow + zustand      editor, wizard, diagnostics
apps/api        FastAPI + SQLAlchemy + Alembic       projects, drafts, revisions, import/export, validation, wizard
packages/core   pure Python (Pydantic)               IR, registry, composition, harness, planner, plugin contracts
packages/schemas JSON Schemas generated from the IR  contract for external tools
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
| Product rename keeps legacy documents readable | Stored designs and exports must survive a rename | [0008](docs/adr/0008-rename-iakare-forge.md) |

All decisions: [docs/adr](docs/adr/README.md).

## Quality

Lint (ruff, eslint), strict typing (mypy, tsc), 150+ Python tests (unit + API + migrations on SQLite and PostgreSQL),
frontend tests, schema drift check, secret scanning (gitleaks) and dependency audits — see
[.github/workflows/ci.yml](.github/workflows/ci.yml). Latest local results are recorded in [PROGRESS.md](PROGRESS.md).

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M0 | Monorepo, IR, registry, persistence, CI | done |
| M1 | Visual studio, import/export, subgraphs, diagnostics | done |
| Demo | Guided wizard (deterministic) + simplified studio | done |
| M2 | First real adapters: model gateway, ingestion, vector search with ACL, answers with citations | next |
| M3 | MCP toolkit, bounded agent, LLM-assisted wizard (Gemini default; OpenAI/Anthropic/custom) | planned |
| M4 | Traces (OTLP), online/offline evaluation, CI quality gate, compiler with plan/apply | planned |

Backlog: [BACKLOG.md](BACKLOG.md) · Known limitations: [KNOWN_ISSUES.md](KNOWN_ISSUES.md) · Security: [SECURITY.md](SECURITY.md)

## How this project is developed

Iakare Forge is built by Douglas Silva **with an AI coding agent** (Claude Code). The author wrote the product
specification ([docs/spec](docs/spec/README.md), in Portuguese) and the non-negotiable engineering rules
([AGENTS.md](AGENTS.md)): IR as the single source of truth, no mocks presented as real, no invented metrics, secrets by
reference only, apply only with explicit approval. The agent implements against those rules; the author reviews,
tests and decides. Commits co-authored by the agent say so in their trailer.

## License

[Apache-2.0](LICENSE). Technical identifiers that predate the rename (`evalmesh.io/*` apiVersions) are still accepted
on import.
