# ADR-0001: Modular monolith with a pure core package

- Status: accepted
- Date: 2026-12-07

## Context
Specs (03, 07) ask for IR, registry, resolver, harness and compiler testable without FastAPI, plus workers later.
AGENTS.md forbids complexity without justification.

## Decision
- `packages/core` (`evalmesh_core`): pure Python (Pydantic, PyYAML, jsonschema). IR, registry, composition, harness, plugin contracts, CLI.
- `apps/api` (`evalmesh_api`): FastAPI + SQLAlchemy + Alembic, thin layer over the core.
- `apps/web`: React + TypeScript + React Flow.
- No Redis/Celery/worker in M0/M1: no asynchronous job exists yet. They are added in M2 (ingestion) with an ADR.
- The CLI lives in `evalmesh_core.cli` (`evalmesh validate|hash|migrate|export`) instead of a separate `packages/cli`
  until it needs API-client features; this avoids a package with no own code.

## Consequences
Core can be used from CLI/CI with no server. Adding workers later requires an outbox table (spec 03), planned for M2.
