# ADR-0022: Estimated cost from a dated price table

- Status: accepted
- Date: 2026-12-08

## Context
Runs, evaluations and judge calls record provider-reported tokens, but no money: ADR-0014, ADR-0016 and ADR-0021 left
cost out because there was no verified price source, and the evaluator status says "Not measured: cost". Spec 05 gives
the formula and its rules: cost = requests × calls × (input tokens × input price + output tokens × output price) / price
unit; caching or discounts only with evidence; currency and timestamp; unknown prices explicit; no static claim about
the latest pricing. Spec 06 lists cost with "price source" as an input and says it "can be estimated".

The official price pages were read on 2026-12-08 (paid tier, Standard processing, USD per 1M tokens):
- OpenAI, https://developers.openai.com/api/docs/pricing: per model a short-context price (input, cached input,
  output) and a long-context price for prompts over 272K input tokens; embeddings priced per input token. The page
  does not say how reasoning tokens are billed.
- Google, https://aistudio.google.com/docs/pricing: per model input, context caching and output "including thinking
  tokens"; `gemini-3.1-pro-preview` has a tier above 200K prompt tokens; `gemini-3.6-flash` and `gemini-3.8-flash`
  have a price until 2026-12-31 and another from 2027-01-01. No date on the page.
- Anthropic, https://platform.claude.com/docs/en/about-claude/pricing (model ids from the models overview): base
  input, cache hits and output; Haiku 5.5 is priced higher when the prompt is over 100,000 tokens. No date on the page.

## Decision
- **A versioned price table in the repository**: `packages/core/iakare_core/pricing/prices.json`, version
  `2026-12-08`. Each entry: provider, model id, USD per 1M tokens for input, cached input and output, an optional
  long-context tier (`aboveInputTokens` with its own prices), an optional validity window (`from`, `until`, UTC dates),
  the official `source` URL and `verifiedOn`. Only prices read on the provider's own page with the model id it gives
  are entered; models without a documented id (e.g. Opus 5, Sonnet 5) are left out. `openai-compatible` endpoints and
  local models are never priced. The table is data, edited by a person with a new source date; nothing fetches prices
  at run time.
- **Estimate per model call**: the call's provider-reported input and output tokens times the prices valid on the
  call's date (UTC), the tier chosen by that call's input tokens. Output tokens are priced as reported (Gemini says they
  include thinking tokens; OpenAI does not say). Cached-input discounts, batch, flex, priority, fast modes and regional
  multipliers are not applied: the adapters do not report cached tokens, so a cached prompt is priced as normal input
  (the estimate can be high, never low for that reason).
- **All or nothing per run**: a run's cost is the sum of its model calls only when every call is priced; otherwise it
  is `null` with the reason (model not in the table, tokens not reported). A partial sum is never shown as a total.
- **Stored when the run ends, with the table version**: `runs.cost_usd` and `runs.cost_note` (the price table version,
  or why there is no estimate); `eval_scores.cost_usd` for judge calls. A later price change does not rewrite history.
  Migration 0007, reversible.
- **Shown as an estimate everywhere it appears**: the run response (`cost`), run detail and list, the Run panel line,
  the evaluation report per target (model calls, judge calls, cost per case, turns without an estimate), the CLI, the
  online summary (requests and judge calls apart). The evaluator's `cost` metric is measured (estimated) when the
  design's model is in the table, and listed as not measured, with the reason, when it is not.
- **Not included, and said so**: embeddings (query and ingestion; the adapters do not return their token usage),
  MCP servers, vector store, storage, compute and egress.

## Consequences
- Cost becomes visible per request, per evaluation target and per judge call, with its date and source.
- Prices change: the table must be updated by hand, with the source and date; outputs carry the table version so a
  stale table is visible. A test checks every entry has an official https source and a date.
- Embedding cost and a cost budget (`runtime.maxDailyEvaluationCostUsd`, already in the IR) are follow-ups; online
  judging stays bounded by the daily judge-call cap of ADR-0021.
