# ADR-0015: Planner adjustments — tailor a template, never author one (M3, part 3b)

- Status: accepted
- Date: 2026-12-08

## Context
ADR-0014 lets a planner model read a description into the wizard's answers, but the designs it led to were always the
same three templates: the model could only say *which* one. A description often carries facts that should change a
design — "policy PDFs of 40–80 pages", "people ask follow-up questions", "check every release" — and the user rightly
expected the suggested elements, settings and metrics to reflect them. Spec 05 still holds: the model is a planner,
not an authority; output is structured JSON, checked by the harness, never executed.

## Decision
- **Adjust, per suggested template.** Each `suggestedTemplates[]` entry may carry an `adjust` object: optional
  features (`inputGuard`, `outputGuard`, `memory`, `evaluation`, `releaseGate`) with a reason each, and up to 12
  setting changes `{node, key, value, why}`. The contract is closed (`extra="forbid"`); prompt version
  `wizard-interpret@2`. The prompt lists the adjustable settings with their schema constraints, from the registry.
- **The rules still compose.** `adjust_stack` rebuilds the template with the requested features, then applies each
  setting only if every check passes; otherwise it is refused with the reason:
  - the node exists in this design and the key is on an allowlist (`TUNABLE`): limits, budgets, chunking, retrieval
    depth, page limit, guardrail options, sampling rate, metrics, gate threshold, model temperature and output tokens.
    Model IDs, endpoints, collections, tool allowlists, credentials, ACL, telemetry redaction and effects are not
    adjustable;
  - the value validates against the component manifest's JSON Schema for that property;
  - protections only tighten: guardrails may be added, never removed; `redactPii`, `requireCitations` and
    `flagPromptInjection` cannot be switched off where the template (or its default) has them on; `block` cannot be
    relaxed to `flag`;
  - cross-field rules: `overlap < chunkSize`; the gate's metric must be one the evaluator computes, and the evaluator's
    metrics must keep it; score thresholds within 0–1; a release gate needs quality monitoring, and turning monitoring
    off removes the gate.
- **Whole-design check.** The adjusted stack must still pass structural validation; if not, every adjustment is
  dropped and the plain template is shown with the reason (`reverted`).
- **Transparent and reversible.** Each candidate carries an `adjustments` report (`by`, `applied` with before → after
  and why, `features`, `rejected`, `reverted`). The UI shows a "Tailored by <model>" diff on the card, and one checkbox
  re-requests the designs without adjustments to compare. `POST /api/v1/wizard/recommendations` accepts
  `adjustments` and `adjustedBy` and re-checks everything server-side; nothing is stored.

## Consequences
- Designs now differ with the description, but only inside a bounded space a reviewer can read in one card.
- A planner can still choose unhelpful values within the allowed range (e.g. a low `topK`); the diff and the "why" make
  that visible, and the rule-based template is one click away. Values are starting points, not measurements.
- The model's output varies between runs: on the same description, live Gemini runs produced a different set of
  adjustments, sometimes none that differ from the template (the card then says so).
- Because of that variability, adjustments are **opt-in** in the UI (decided 2026-12-08, BACKLOG M3-12): the designs
  open as the plain templates, which are the same on every run, and a checkbox applies the voted adjustments
  (ADR-0016). The API is unchanged: `recommendations` applies adjustments only when the client sends them. To be
  revisited when per-concern planners (M3-10) are measured.
- Adding components outside the five features, or editing edges, remains out of scope (canvas assistant, BACKLOG M3-9).
