# ADR-0005: Registry manifests as data, status gating, no fake adapters

- Status: accepted
- Date: 2026-12-07

## Decision
- Manifests are JSON files under `evalmesh_core/registry/manifests/`, validated against `ComponentManifest` at load.
  Uploaded manifests never execute code.
- Each manifest has `status: planned | experimental | implemented` and `executable: bool`. The loader rejects
  `executable: true` unless an adapter is registered in code with passing contract tests (none in M0/M1).
- Ports declare `type` (semantic type, e.g. `inference.service.v1`), `direction`, `kind`
  (`data|dependency|control|telemetry`), `cardinality`, `required`. Edges must match type and kind exactly; no
  silent coercion (spec 03).
- Model provider entries (Gemini, OpenAI, Anthropic, OpenAI-compatible) exist only as `planned` design-time components.

## Consequences
The canvas can design full architectures today while clearly showing nothing runs yet.
