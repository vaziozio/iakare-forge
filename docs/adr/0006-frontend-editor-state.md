# ADR-0006: Frontend editor state, history and autosave

- Status: accepted
- Date: 2026-12-07

## Decision
- The editor store (zustand) holds the IR document itself; React Flow nodes/edges are derived views for the current
  breadcrumb path. No parallel graph model.
- Undo/redo keeps up to 100 IR snapshots; drag updates are committed to history on drag stop.
- Drafts are autosaved to `localStorage` per stack and saved to the server with `If-Match: <draft_version>`.
- Client-side connection checks mirror server rules (type, kind, direction, cardinality); the server validator remains
  authoritative.
- TypeScript IR types are hand-maintained in `apps/web/src/ir/types.ts` for M1 (debt: generate from
  `packages/schemas`, see BACKLOG).
