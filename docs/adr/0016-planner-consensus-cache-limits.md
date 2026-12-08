# ADR-0016: Planner consensus, cache and limits

- Status: accepted
- Date: 2026-12-08

## Context
The planner model (ADR-0014/0015) can answer the same description differently from one call to the next: on the same
HR description, live Gemini runs tailored the Robust design differently, and once not at all. Lowering the temperature
is not available everywhere: the Gemini API documentation says Gemini 3.6+ and Gemini 4 ignore custom `temperature`,
`top_p` and `top_k` (read 2026-12-08), the Anthropic API version this project pins removed `temperature`, and some
OpenAI models accept only their default. A seed adds nothing at temperature 0 (greedy decoding) and is documented by
Google only as the seed used in decoding, with no promise of reproducible output. Separately, `/wizard/interpret` had no
cache and no limit: every click was a new paid call.

## Decision
- **Consensus, item by item** (`iakare_core.planner.consensus`). Hosted planners are sampled 3 times concurrently
  (`IAKARE_PLANNER_SAMPLES`; the local model server uses 1). Each answer, suggested template, feature switch and setting
  change is voted separately; a majority of the valid samples keeps it. Answers and settings never mix between items.
  - A numeric value proposed by at least three samples, with no majority, takes the median (`median_low`: always one of
    the proposed values). Daily users and numeric settings only.
  - An answer without a majority is taken from the keyword rules when they found it in the text, otherwise left to the
    form; either way it is reported as *no agreement* and the user chooses. A template without a majority falls back
    to the rules' suggestion.
  - Two valid samples must agree; one valid sample keeps its answers but never tailors a design.
  - A transient provider failure (503, 429, timeout: no reply, nothing charged) is retried once per sample after a
    short pause; an invalid reply is repaired once instead (ADR-0014). Samples that still fail drop out of the vote
    and are listed; with none left, the keyword rules answer, as before. The live measurement showed why: a run left
    with two samples by 503s decided an answer the full vote decided differently.
- **Temperature 0 where the provider honours it** (`planner_temperature`): Gemini below 3.6 and OpenAI-compatible
  endpoints; not sent to Gemini 3.6+, Anthropic or OpenAI, with the reason in the response. Consensus does not depend on
  it. No seed is sent.
- **Cache and single-flight, in memory only** (`PlannerGate`). Key: SHA-256 of the system prompt, the user prompt,
  provider, model, endpoint, samples and temperature, so a new prompt version or registry change misses the cache. A
  successful interpretation is reused for 24 h (bounded LRU, 256 entries); rule fallbacks are not cached. Identical
  requests in progress share one call. `refresh: true` ("Ask the planner again") skips the cache. Nothing is written to
  disk; the description is not kept (only the hash key and the resulting proposal, in process memory, until expiry or
  restart).
- **Limits per installation**: interpretations per minute (default 10) and provider-reported tokens per UTC day
  (default 300 000). Over a limit no call is made; the keyword rules answer with the reason. A cached answer is still
  served. Tokens, not money: there is no verified price source.
- **Recorded with the design.** Applied adjustments are written to `provenance.tailoredBy` and
  `provenance.adjustments` (target, before, after, why). Provenance is outside the semantic hash, so the design hash
  does not change.

## Consequences
- Three samples cost about three times the tokens of one, in about the same time (concurrent). The cache makes a repeated
  request free and identical.
- Agreement is not correctness: three samples can agree on a wrong answer. Accuracy is measured separately on a fixed
  set (`examples/planner-eval`), and the result is recorded in PROGRESS.
- The cache and limits are per process: several API replicas would each have their own (M5, with a shared store).
- The vote is shown to the user (e.g. "2/3", "median of 60, 80, 100", "no agreement: choose"), so an ambiguous
  description is visible instead of silently decided.
