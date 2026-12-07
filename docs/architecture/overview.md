# Architecture overview (M0/M1)

```mermaid
flowchart LR
  subgraph Browser
    UI[Studio: React + React Flow\nzustand store holds the IR]
  end
  subgraph API[evalmesh_api - FastAPI]
    R[Routers /api/v1] --> S[Services: draft / revisions / import / export]
    S --> DB[(PostgreSQL / SQLite)]
  end
  subgraph Core[evalmesh_core - pure Python]
    IR[IR v2alpha1 + canonical hash] --- REG[Registry manifests + templates]
    IR --- CMP[Composition: flatten subgraphs]
    CMP --> H[Harness: structural rules]
    REG --> H
    PL[Plugin SDK contracts]
  end
  UI -- REST JSON --> R
  S --> Core
  CLI[evalmesh CLI] --> Core
```

## Single source of truth
The `StackSpec` document is what the canvas edits, what the API stores (draft + immutable revisions), what YAML/JSON
export contain and what the validator reads. React Flow nodes/edges are derived views for the current subgraph path.

## Lifecycle implemented
`draft (mutable, If-Match) → revision (immutable, numbered, semantic + content hash) → validation run (persisted report)`.
Plan / approve / apply / verify are not implemented (M4); the UI keeps the Plan button disabled.

## Validation pipeline
1. Safe parse (YAML without tags/aliases, size/depth limits) → migrate (v1 → v2) → Pydantic schema.
2. Inline secrets rejected at the API boundary (never persisted).
3. Flatten subgraphs (qualified IDs `sg/inner`, public ports, parameter bindings).
4. Rules: registry resolution, deployment mode, config JSON Schema, readiness, credentials, edges (direction, type, kind,
   cardinality, duplicates, self-loop), required inputs, any-of inputs, cycles (execution and dependency graphs),
   public-port typing, entrypoints, policies, egress consent (status `unknown`, never pass).
5. Report: `blocked | passed_with_warnings | passed`, per-node state (`configured | pending | invalid | disabled`),
   `executable: false` always in M1.

## Edge kinds
| Kind | Meaning | Canvas style |
|---|---|---|
| data | typed payload flow | solid blue |
| dependency | provider/capability binding, not request flow | dashed violet |
| control | execution order/condition | dotted amber |
| telemetry | async, non-blocking | thin grey, animated |
