# ADR-0007: Deterministic wizard before the LLM planner

- Status: accepted
- Date: 2026-12-07

## Context
A demo needs a guided path ("answer a few questions → get an architecture") before M3, where the LLM planner
(Gemini default; OpenAI/Anthropic/custom) arrives. Spec 05 already defines a deterministic template fallback, and the
project rules forbid letting an LLM choose secrets, invent plugins or grant permissions.

## Decision
- `evalmesh_core.planner.wizard` composes candidates (lean / balanced / robust) from **registered components only**,
  by explicit rules over a small `WizardInput` (use case, data sensitivity, model provider, priority, evaluation, users).
- Every candidate is validated by the same harness as hand-made designs; candidates with blockers are never returned.
- Values the wizard cannot know are left **unset** (model IDs, MCP URL, self-hosted endpoint, embedding provider for
  Anthropic), so those nodes show as `pending`. Credentials are `secret://app/<provider>-api-key` references only.
- `provenance.origin = "wizard"`, `provenance.planner = "deterministic-rules@1"`; the UI states "No LLM was used and
  nothing was measured". No cost, latency or quality numbers are produced.
- Endpoint `POST /api/v1/wizard/recommendations` is stateless; the UI persists the chosen candidate through the normal
  `POST /api/v1/stacks` (draft + revisions, same IR).

## Consequences
- The M3 LLM planner must emit the same `Candidate` structure and pass the same harness; this module becomes its
  fallback and its regression oracle.
- Rules are code, versioned by planner id; changing them changes `deterministic-rules@N`.
