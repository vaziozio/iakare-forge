# ADR-0014: LLM-assisted wizard — the planner interprets, the rules compose (M3, part 3)

- Status: accepted
- Date: 2026-12-08

## Context
Spec 05 makes the LLM "planejador, não autoridade": candidates may contain only registered components and valid
parameters, output is JSON validated by the harness, one repair attempt, then a deterministic fallback that names its
origin. Spec 04 asks for Gemini by default with OpenAI, Anthropic or a custom endpoint selectable, separate from the
application's own model, and no implicit transfer of data to the planner. Spec 02 requires a review step before
candidates are generated.

## Decision
- **The model interprets; it does not compose.** It turns a free-text description into the wizard's own typed answers
  (use case, data sensitivity, model provider, priority, evaluation, daily users), each with a confidence and whether
  it was *stated* or *inferred*, plus 1–3 suggested templates with a reason, assumptions and missing inputs. The
  architectures are still built by the deterministic builder (ADR-0007) and checked by the harness and the runtime
  compiler, so the planner cannot add components, IDs, settings, credentials or permissions: there is no field for
  them, and the schema forbids extra keys.
- **Closed contract, validated in code** (`iakare_core.planner.assist`): one JSON object; enums only; at most 8
  assumptions and missing inputs of 300 characters; control characters stripped. One deterministic leniency: a bare
  value is wrapped as a low-confidence inference and still validated. Invalid → one repair turn listing the validation
  errors → still invalid → keyword rules, with the reason returned.
- **Keyword rules** (`interpret_rules`, English and Portuguese) are both the fallback and the baseline. When the model
  answered, the API lists *disagreements*: answers where a keyword in the description points elsewhere (e.g.
  "salaries" → confidential).
- **Planner choice.** Gemini by default (documented default model from the manifest, key `secret://app/gemini-api-key`
  from the encrypted store); OpenAI or Anthropic with an explicit model ID; an OpenAI-compatible endpoint (SSRF guard);
  the installation's local model server; or rules only. JSON mode is requested where the API has one (OpenAI-compatible
  `response_format`, Gemini `response_mime_type`); Anthropic relies on the prompt.
- **Consent and data.** Only the description is sent — no documents, no stack, no secrets. A hosted planner needs
  `consent: true` (a checkbox in the UI); local and rules need none. The description is quoted to the model as
  untrusted data, prompt-injection signals are reported, and nothing is stored or logged (no run record, no audit
  event with the text). The prompt is versioned (`wizard-interpret@1`) and returned with the result.
- **Review before candidates.** The answers prefill the form, and every one stays editable; the planner's template
  suggestions appear on the candidate cards, labelled with the model that made them.

## Consequences
- A small local model (qwen3:1.7b) often breaks the contract or misreads the description (PROGRESS): it is usable for
  trying the flow offline, not as a reliable planner. The fallback and the disagreement check make that visible rather
  than hiding it.
- Uploading requirement files (metadata processed locally, preview and consent before sharing content) and the canvas
  assistant (patch JSON with diff) are not part of this step.
- Cost per interpretation is not computed (no verified price source); tokens are shown as provider-reported.
