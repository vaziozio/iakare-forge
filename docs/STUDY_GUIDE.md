# Study guide — own the codebase

A checklist for the maintainer to be able to explain, defend and change every part of Iakare Forge without help.
Each block: questions you should answer out loud, where the answer lives, and an exercise to do **by hand**.
Answers are intentionally not written here.

## 1. Architecture IR (`packages/core/iakare_core/ir/`)
- Why is the IR the source of truth instead of the React Flow graph?
- What exactly goes into the semantic hash, what is excluded, and why? What breaks if layout were included?
- Why do lists get sorted before hashing? Which lists, and by what key?
- What does the custom YAML loader refuse (aliases, tags, duplicate keys, size/depth) and which attack each refusal stops?
- How does `evalmesh.io/v1alpha1` become `iakare-forge/v2alpha1`, and why are edge kinds rewritten?

Read: `models.py`, `canonical.py`, `yaml_io.py`, `migrate.py`, ADR-0002, ADR-0008.
Exercise: add an optional field to `Node` (e.g. `owner`), regenerate schemas, and decide — with a test — whether it
belongs in the semantic hash.

## 2. Registry and ports (`registry/`, `registry/manifests/`)
- What is a port contract (type, kind, direction, cardinality)? Who checks it on the client and on the server?
- Why are most components `planned`, 15 `experimental`, and none `implemented`? What evidence promotes a component?
- How does a template become a subgraph instance, and why does the instance copy the graph (ADR-0004)?

Exercise: write a new manifest (e.g. a reranker) with a JSON Schema config, add it to a design, and connect it.

## 3. Harness (`harness/`)
- How are rules versioned, and why does a diagnostic carry `ruleId` + `ruleVersion`?
- Difference between `blocked`, `passed_with_warnings`, `passed`; and between node states `configured/pending/invalid`.
- Why is "unknown" a separate status from "fail"?

Exercise: implement a new rule (e.g. "a retriever must declare `topK` ≤ 20") with unit tests for pass, fail and unknown.

## 4. API (`apps/api/iakare_api/`)
- Why drafts with `If-Match` (412/428) and immutable revisions? What does idempotent commit mean here?
- What is RFC 9457 and what does the correlation ID buy you in support?
- Where are inline secrets rejected, and why is the rejected value never echoed back?
- What is logged per request and what is deliberately not?

Exercise (the diff itself now exists: `iakare_core/ir/diff.py`, `GET /api/v1/stacks/{id}/diff`, ADR-0035): read `diff_specs` and explain why "no changes" always matches equal semantic hashes; then add a test where a node moves into a subgroup and decide how that should read.

## 5. Wizard (`planner/wizard.py`, ADR-0007)
- Why rules before an LLM? What must an LLM planner output to be accepted?
- Why are model IDs left unset instead of filled with a "reasonable default"?
- How does the test suite guarantee that no wizard combination returns an invalid design?

Exercise: add a fourth use case (e.g. "summarise meeting notes") with its rules and parametrised tests.

## 6. Frontend (`apps/web/src/`)
- How does the editor store derive React Flow nodes from the IR? How is a drag recorded as one undo step?
- How does the client prevent a secret from ever reaching state, autosave or the server?
- Why is validation debounced and how are stale responses ignored?

Exercise: add keyboard shortcut `?` that opens a small help overlay listing the shortcuts.

## 7. Runtime (`packages/runtime`, `apps/api/iakare_api/runtime`, ADR-0009..0011)
- Why does only a saved revision run? What does `compile_serving` refuse and how does the reason reach the UI?
- Follow one question end to end: which spans are created, where is the ACL applied **twice**, and why twice?
- Why are vectors stored without text? What breaks if the embedding model changes (fingerprint), and how does reindex
  swap without downtime?
- Envelope encryption: what is the data key, what is the master key, how does rotation work, what happens without a key?
- Why a database job table instead of Redis? How does the claim avoid double execution? Which errors are retried?
- SSRF: which addresses are always blocked, which only when private endpoints are disabled, and what is the rebinding gap?

Exercise: add a `retrieval.dense` option `minScore` that drops hits below a threshold, with an executor test and an API
test; decide whether it belongs in the embedding fingerprint.

## 8. Operations
- Why are containers read-only, non-root, with ports bound to 127.0.0.1?
- What does each CI job prove? What would you add first when going to production?

Exercise: break a test on purpose, push to a branch, and read the CI failure end to end.

## Interview drill
Explain in two minutes each: the semantic hash; the harness; why nothing is marked executable; the wizard's honesty
rules; one bug found during verification and how it was caught (see PROGRESS.md).
