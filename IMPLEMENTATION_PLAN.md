# Implementation Plan

Source of truth for requirements: `AGENTS.md`, `docs/spec/README.md`, specs `docs/spec/01`–`18` (PT-BR, v2) and `examples/`.
This file is the engineering plan (English). Progress evidence lives in `PROGRESS.md`.

## Guiding constraints (from AGENTS.md / specs)
- The versioned Architecture IR (`iakare-forge/v2alpha1` StackSpec) is the single source of truth. Canvas,
  YAML import/export, validator and (later) wizard/compiler all operate on it.
- No fake integrations. Every registry component is `planned` until an adapter passes contract tests.
  Nothing is marked executable in M0/M1.
- Deterministic validation only; no LLM in M0/M1.
- No secrets inline: only `secret://` references. Import rejects inline secrets.
- Modular monolith: `iakare_core` (pure Python, no FastAPI) + `iakare_api` (FastAPI) + `apps/web`.

## Milestone breakdown

### M0 — Foundation (this delivery)
| # | Task | Acceptance criteria |
|---|---|---|
| M0.1 | Monorepo scaffold (`apps/api`, `apps/web`, `packages/core`, `packages/schemas`, `infra/compose`, `tests/`, `docs/`) | Fresh clone installs with documented commands |
| M0.2 | IR v2 models (Pydantic), canonical JSON, SHA-256 semantic hash | Hash stable across key order / node order / layout; changes on semantic edit |
| M0.3 | v1 → v2 migration | `examples/stack-v1-legacy.yaml` migrates and validates |
| M0.4 | Safe YAML/JSON IO | Rejects unsafe tags, aliases (billion laughs), oversize input |
| M0.5 | Component Registry (manifests as data) + plugin contracts (Protocols, typed results, ExecutionContext) | All example `componentRef`s resolve; all components `planned`, none executable |
| M0.6 | Generated JSON Schemas in `packages/schemas` | CI test fails if schemas are stale |
| M0.7 | FastAPI app: health live/ready, RFC 9457 errors, correlation ID, registry endpoints | Integration tests green |
| M0.8 | Persistence: SQLAlchemy + Alembic reversible migration (projects, stacks, revisions, validation runs, audit) | upgrade → downgrade → upgrade passes |
| M0.9 | Docker Compose (Postgres, API, Web) with health checks, non-root images | `docker compose up` healthy |
| M0.10 | CI workflow (ruff, mypy, pytest, eslint, tsc, vitest, build, docker build, gitleaks) | Workflow file present; same commands pass locally |

### M1 — Studio (this delivery)
| # | Task | Acceptance criteria |
|---|---|---|
| M1.1 | Structural harness: graph, ports, types, edge kinds, cardinality, required ports, cycles, config JSON Schema, credential refs, inline secrets, subgraph mapping | Diagnostics per spec 05 shape; unknown ≠ pass; fixtures for each rule |
| M1.2 | Subgraphs: instances with internal nodes/edges, public ports, parameter bindings, deterministic flatten with source map; templates Enterprise RAG and Agent Toolkit | Flatten deterministic; recursive refs / missing mappings / duplicate IDs rejected |
| M1.3 | Stack API: create, draft with If-Match, immutable revisions, import, export (YAML/JSON), validations | Round-trip without loss; 412 on stale If-Match |
| M1.4 | Canvas: React Flow, palette (search by name/capability/status), typed handles, edge styles per kind + legend, minimap, zoom/pan | Invalid connection rejected client-side and server-side |
| M1.5 | Inspector: schema-driven config forms, secret refs, deployment mode, compatible-component suggestions | Editing updates IR; no secret values handled |
| M1.6 | Subgraph drill-down with breadcrumb; template instantiation | Expand/collapse does not change semantic hash |
| M1.7 | Undo/redo, localStorage autosave, save draft, commit revision | Refresh preserves draft |
| M1.8 | Diagnostics panel; click focuses node; node status visual (configured/pending/invalid/planned) | |

### Later milestones
Follow `docs/spec/07-roadmap.md` (M2 runtime + model gateway + RAG; M3 MCP + agent + wizard + harness; M4 OTLP/evals/gate/compiler; M5 hardening). See `BACKLOG.md`.

## Verified dependency versions (checked 2026-12-07 against PyPI / npm registry)
| Package | Version | License | Notes |
|---|---|---|---|
| fastapi | 0.165.2 | MIT | |
| pydantic | 2.14.4 | MIT | |
| pydantic-settings | 2.16.4 | MIT | |
| sqlalchemy | 2.1.10 | MIT | |
| alembic | 1.20.1 | MIT | |
| psycopg[binary] | 3.3.9 | LGPL-3.0-only | Used unmodified as a library; compatible with Apache-2.0 distribution (see ADR-0003) |
| uvicorn | 0.56.0 | BSD-3-Clause | |
| pyyaml | 6.0.4 | MIT | safe loader only |
| jsonschema | 4.26.0 | MIT | Draft 2020-12 config validation |
| httpx | 0.29.0 | BSD-3-Clause | test client |
| pytest / pytest-cov | 9.2.0 / 7.1.0 | MIT | |
| ruff / mypy | 0.17.6 / 2.4.1 | MIT | |
| react / react-dom | 19.3.1 | MIT | |
| @xyflow/react | 12.12.1 | MIT | v13.0.3 exists; pinned to 12.x (stable, documented API); upgrade tracked in BACKLOG |
| zustand | 5.1.0 | MIT | editor state + history |
| yaml | 2.9.1 | ISC | client-side YAML preview only |
| vite / @vitejs/plugin-react | 8.4.1 / 6.3.1 | MIT | |
| typescript | 6.0.3 | Apache-2.0 | TS 7 not yet supported by typescript-eslint (peer `<6.1.0`) |
| eslint / typescript-eslint | 10.16.0 / 8.74.0 | MIT | |
| vitest / jsdom | 5.1.2 / 31.0.1 | MIT | |

Redis, Celery, LiteLLM, OpenTelemetry, MCP SDK, Qdrant, Ragas, DeepEval are **not** added in M0/M1: there is no
code that needs them yet (ADR-0001). They are introduced in M2–M4 with fresh version/licence verification.

## Risks
| Risk | Impact | Mitigation |
|---|---|---|
| IR shape churn once runtime/wizard land | Migrations, broken saved stacks | `apiVersion` + explicit migrations module; schema generated from code; fixtures |
| Spec ambiguity on subgraph representation (template vs inline) | Divergent canvas/compiler semantics | ADR-0004: instances carry inline nodes + `templateRef` provenance |
| Catalog pressure to show "logos" | Fake integrations | Status `planned` by default; executable only with contract tests |
| Windows dev env vs Linux CI/containers | Path/line-ending bugs | `.gitattributes`, CI on Linux, Compose smoke locally |
| No auth in local mode | Exposure if bound publicly | Compose binds `127.0.0.1` only; auth/RBAC in M5 backlog (KNOWN_ISSUES) |
| React Flow major upgrade (v13) | Rework | Isolated canvas module; tracked in BACKLOG |

## Spec gaps / inconsistencies found
1. `examples/stack-v1-legacy.yaml` edge `app.traces → collector.ingest` uses kind `data`; v2 semantics (13) make OTLP ingest `telemetry`. Migration rewrites kinds for telemetry ports and records a note.
2. `examples/stack.yaml` has `layout: {}` and no positions: canvas applies deterministic auto-layout on load (layout is non-semantic).
3. Spec 03 says "revision increments on semantic or layout edits" while drafts are mutable: implemented as draft (mutable, optimistic concurrency) + immutable numbered revisions created explicitly.
4. Spec 13 `SubgraphSpec` lists `parameterBindings` but not how overrides conflict; implemented: binding value wins and conflict is a warning diagnostic.
5. `evaluator.bundle` with deterministic metrics does not need a judge, but `faithfulness` does: judge port optional on bundle, required on `evaluator.faithfulness`.
6. Spec 03 lists many tables (tenants, users, plans, approvals…) — only those needed for M0/M1 are created; others arrive with their milestones.
