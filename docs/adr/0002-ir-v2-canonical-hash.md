# ADR-0002: IR v2alpha1 canonical form and semantic hash

- Status: accepted
- Date: 2026-12-07

## Decision
- `apiVersion: evalmesh.io/v2alpha1`, `kind: StackSpec`. Pydantic models are the canonical definition; JSON Schema is
  generated into `packages/schemas/` and checked in CI.
- **Semantic hash** = SHA-256 over canonical JSON (UTF-8, sorted keys, no whitespace) of the stack with these removed:
  every `layout` field (top-level and inside subgraph instances), the identity/bookkeeping metadata `metadata.id`, `metadata.project`, `metadata.revision`, and `provenance`. (Found by the export→import round-trip test: identity must not make two copies of the same architecture differ.) The target environment is bound separately by approvals (M4). Lists whose order is not
  semantic (`nodes`, `edges`, `subgraphs`, `entrypoints`, `policies`, `publicPorts`) are sorted by `id`.
- **Content hash** = same canonical JSON including layout and provenance (still without identity metadata); used to detect "nothing changed" when committing a revision.
- Secrets are never inline: `credentialRefs` values must match `secret://…`; config keys that look like secrets with a
  non-reference value are a blocker.
- v1alpha1 documents are migrated explicitly (`evalmesh_core.ir.migrate`) with a list of migration notes.

## Consequences
Moving nodes, collapsing/expanding a subgraph or re-ordering YAML never changes the semantic hash; approvals (M4) bind to it.
Defaults are not injected before hashing, so `{}` and `{"x": default}` hash differently — documented limitation.
