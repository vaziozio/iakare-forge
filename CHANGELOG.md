# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased] — Guided demo (wizard + simplified studio)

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
