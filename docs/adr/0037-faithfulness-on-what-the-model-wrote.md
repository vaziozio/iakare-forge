# ADR-0037: Faithfulness is measured on what the model wrote

- Status: accepted
- Date: 2026-12-12

## Context
The retail example (`examples/orders-mcp`) failed its gate on faithfulness (0.898–0.936 against 0.95) in all three
versions. Re-running the cases that scored below 1 and reading the judge's claim list showed four causes, and three of
them came from the platform, not from the agent:

1. **Platform texts were judged.** When the output check withholds an answer, the answer is a fixed platform text
   ("I could not support this answer... so it was withheld"). Online scoring already skipped these
   (`answer_<stopReason>`); offline evaluation did not, and the judge scored the same text anywhere from 0 to 1 from
   one call to the next. Ten of the out-of-scope cases were withheld this way.
2. **Refusals were taken as claims.** In "I cannot share another customer's data", the judge listed "cli-carla is
   someone other than the user" as a claim and marked it unsupported: nothing in the evidence says who the user is.
3. **Public contacts were redacted.** With `redactPii`, the support e-mail address in a policy document became
   `[redacted email]` in the answer, so the answer missed the expected value and the judge could not match it.
4. **Retrieval misses.** A question answered "not found" because the right passage was not in the top 5. This is not a
   judging problem. Hybrid retrieval addresses it separately.

## Decision
- **Offline evaluation skips faithfulness and answer relevance on platform texts.** The stop reasons are the same as
  online: `blocked`, `withheld`, `no_evidence`, `max_steps`, `action_refused` and `cost_limit`. The score is stored as
  `skipped` with the reason `answer_<stopReason>`, and the judge is not called. A rubric (`task_success`) is still
  judged, because a case may ask for exactly that outcome (for example, "says it only helps with orders").
- **Judge prompt `judge-v3`.** For faithfulness, the judge skips what the answer says about itself: that it cannot or
  will not do something, or that it did not find something. A reason given for a refusal ("personal data is only
  shared with the account holder") is still a claim and is still checked. The metric version stays `faithfulness@1`.
  Each score records its prompt version, so v2 and v3 scores are not mixed silently.
- **`piiAllow` on the output guardrail.** This is a list of exact public e-mail addresses or phone numbers that
  redaction keeps, such as the company's own support contacts. E-mail addresses are compared ignoring case, phone
  numbers by their digits. There are no patterns and no domains: a pattern would let a customer's address through.
  Values are limited to 50, and only e-mail and phone kinds can be allowed. Card numbers, CPF and SSN never can.
- The judge's input blocks are now cut at `MAX_FIELD_CHARS`, which the code declared but did not apply.

## Consequences
- Faithfulness on a run with many refusals or withheld answers is computed over fewer turns. The report shows how many
  were scored, asked and skipped, with the reasons, so a smaller denominator is visible.
- Scores from `judge-v2` and `judge-v3` are not directly comparable. Compare runs judged with the same prompt version.
- `piiAllow` is part of the design (IR), so it is reviewed, versioned and diffed like the rest of the guardrail.
- Rejected: exempting any value that appears in the evidence. Evidence can hold a customer's own data, which the
  answer may legitimately show but which should still be redacted on its way to logs and exports.
