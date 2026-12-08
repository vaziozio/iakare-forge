# ADR-0013: Deterministic guardrails on the request path (M3, part 2)

- Status: accepted
- Date: 2026-12-07

## Context
Spec 04 lists "guardrails determinísticos" in the MVP and spec 14 puts them between the agent and the response. The
wizard's Balanced and Robust designs place `security.input` before the agent and `security.output` after it; until now
they were design-only and blocked a run. Data sent to a hosted provider must be minimised for confidential designs.

## Decision
- **No model in the loop.** Both checks are pure functions (`iakare_runtime.guardrails`): no network, no LLM judge, no
  added latency worth measuring. They record outcome, signal names and counts — never the text they inspected.
- **Placement is validated at compile time.** Path `runtime.http → [security.input] → agent.bounded →
  [security.output] → runtime.response`; a check on the wrong side, or twice, blocks the run with a reason.
- **Input check (`security.input`).**
  - `maxInputChars` (default 4000, the API's own cap): longer questions are blocked before retrieval or any model call.
  - Prompt-injection *signals*: instruction override, system-prompt extraction, role override, fake role markers
    (English and Portuguese), plus zero-width/bidi characters; text is NFKC-folded first. `onPromptInjection: flag`
    (default) records the signals and continues; `block` answers with a fixed message, and nothing runs or is
    remembered. These are pattern matches: they catch common phrasings and miss paraphrases. The UI says so.
  - `redactPii`: e-mail, phone, payment card (Luhn), CPF (check digits) and US SSN patterns are replaced in the
    question, retrieved passages and tool results **before** they are sent to the embedding or model provider or kept
    in memory. The wizard turns it on for confidential data with a hosted model.
- **Output check (`security.output`).**
  - `requireCitations` (default true): an answer is released only if it has a valid citation or rests on a successful
    tool call; fixed platform messages (no evidence, step limit) are exempt. Otherwise the answer is withheld with a
    fixed message and `stopReason: withheld`. Compiling fails if it is on and the agent has neither a retriever nor a
    toolkit (it could never pass).
  - `redactPii`: the same patterns, applied to the answer and to returned citation text.
  - With an output check, text is never streamed before it is checked: the checked answer is sent once.
- **Observability.** Spans `guardrail.input` / `guardrail.output` (status `blocked` / `withheld`), and a `guardrails`
  list in the invoke body and the `done` event.

## Consequences
- Wizard Balanced and Robust designs run.
- Redaction is pattern-based: it reduces exposure and does not prove a text is free of personal data. Names and
  addresses are not detected. A model-based or service-based classifier (e.g. a PII service) would be a separate,
  explicitly configured component, not a silent upgrade of this one.
- Flag mode is the default to avoid refusing legitimate questions on a false positive; operators choose `block`.
