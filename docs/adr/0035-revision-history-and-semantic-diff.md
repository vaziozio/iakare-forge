# ADR-0035: Revision history and a semantic diff between versions (M1-D4)

- Status: accepted
- Date: 2026-12-11

## Context
Saving a version creates an immutable revision (ADR-0002). The editor shows only the latest number (`v3`). Nobody
can see what changed between two versions without exporting both and comparing YAML by hand. A text diff of the
YAML is also misleading:
- node and edge order, key order and layout moves show up as changes, although the semantic hash ignores them;
- a changed prompt or `topK` is buried in a long document.

Two later items need the same comparison: the autosave conflict view (M1-D10) and template upgrades (M1-D11).

## Decision

### The diff lives in the core, over the IR
`iakare_core.ir.diff.diff_specs(before, after)` compares two `StackSpec` objects and returns a `StackDiff`. It
uses the same rules as the semantic hash (ADR-0002), so "no changes" and "same semantic hash" always agree:
- Items in `nodes`, `edges`, `subgraphs`, `entrypoints`, `policies` and `publicPorts` are matched **by id**, not by
  position. Each one is `added`, `removed` or `changed`.
- A changed item lists its changed **fields** as dotted paths (`config.topK`, `credentialRefs.apiKey`,
  `target.port`), with the value before and after. Nested dicts are walked; lists that have no ids are compared
  as one value.
- Subgraphs are walked recursively. A change inside one carries its path (`retrieval/rerank`).
- Architecture-level fields (description, environment, `requirements`, `runtime`) form one `architecture` item.
- Layout, the identity metadata (`id`, `project`, `revision`) and provenance are **not** listed as changes. The
  result only says whether layout or provenance differ (`layoutChanged`, `provenanceChanged`), so a version that
  only moved boxes is shown as such.

Values are shown as they are stored. Credentials are already `secret://` references in the IR and never values,
so the diff cannot leak a key.

### API
`GET /api/v1/stacks/{id}/diff?from=<revision>&to=<revision|draft>`:
- `to` defaults to `draft`, the server draft;
- `from` defaults to the latest revision;
- it needs `stack:read`, like reading a revision;
- the answer carries both semantic hashes and `identical` (the semantic hashes are equal).

The list of revisions already exists (`GET /stacks/{id}/revisions`).

### UI
A **History** panel in the editor, opened from the version chip next to the architecture name or from
*More → Version history*. It lists the server draft and every revision (number, message, time, registry version).
Two selectors choose what to compare. By default it compares the draft with the latest version, or, if they are
the same, the latest version with the one before. Changes are grouped by kind (components, connections,
subgroups, entry points, policies, architecture), and each field shows its value before and after. Long values,
such as prompts, are cut and can be expanded.

Unsaved edits in the browser are not on the server, so they are not in the diff; the panel says so when the
editor has unsaved changes.

### Not in this step
- Restoring an old version into the draft. It is a write and needs its own confirmation flow.
- The autosave conflict view (M1-D10) and template upgrades (M1-D11). Both will reuse `diff_specs`.
- A text (line) diff of the YAML.

## Consequences
- The diff never disagrees with the semantic hash. Tests check this for shuffled order and layout-only edits.
- Comparing two revisions costs two row reads and an in-memory walk. Architectures are small (tens of nodes), so
  nothing is cached.
