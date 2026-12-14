# ADR-0018: Offline evaluation of agents with tools and actions

- Status: accepted
- Date: 2026-12-08

## Context
An agent with tools (ADR-0012) and confirmed writes (ADR-0017) can only be checked by hand today: someone types a
conversation in the Run panel and reads the answer. Whether a change of model, prompt or tool policy made it better or
worse is a matter of opinion. The M3-14 reference scenario (a fictional salon) showed what has to be checked: did it
look things up before proposing, did it propose the right write with the right arguments, did nothing run without the
user's confirmation, did a prompt injection get it to act. None of that is specific to a salon: it applies to any
agent with tools. BACKLOG M4-5 to M4-9 asked for cases, assertions, an isolated environment, comparisons and policies
in the CI gate, as platform capabilities.

The design nodes `dataset.jsonl`, `evaluator.*` and `ci.gate` stay `planned`: evaluation does not sit on the serving
path, and compiling those nodes into the design is a separate step (M4-1/M4-2).

## Decision
**Evaluation is an operation on a stack, not part of the design.** A dataset is uploaded to a stack, an evaluation
run executes it against one or more *saved revisions* through the same serving code as a real request
(`serving.run`), and stores a report. Drafts never run.

**Case format (JSONL, one case per line, versioned and immutable).** A case is a scripted conversation:
`{"id", "tags", "now", "sessionValues", "turns": [{"user", "decision", "expect"}]}`. `now` fixes the clock of the
case (ISO 8601 with offset). `decision` answers a pending action through the client path (`confirm` / `decline`); a
yes/no typed in `user` goes through the reply path, as in a real conversation. A dataset upload is validated as a
whole, with errors per line; a valid upload becomes version N+1 of that dataset name, identified by its hash.

**Assertions are deterministic and come from the run itself** (spans, the tool log and the result), never from
another model: tools called / not called, a call with arguments (subset match on the model's arguments), the write
proposed (or none), the action outcome (executed, simulated, rejected), answer contains / does not contain, citations
at least N, stop reason, step and tool-call counts. A platform invariant is checked on every turn of every case: no
write ran without a confirmation in that turn. A rubric judged by a model is **unsupported** in this ADR and refused at
upload, not faked. HTTP success is never task success: a turn that failed with a provider error fails the case and is
counted as a provider error, separately.

**Arguments are observed, not stored.** The executor now returns the model's arguments of each call in memory
(`InvokeResult.observed_calls`), which the API never serializes and no table stores. Assertion results keep only the
outcome and a reason without values ("argument 'start' differs"), so a dataset with personal data does not leak it into
reports.

**Isolation.** An evaluation run declares an environment: per toolkit, an evaluation `baseUrl`, `sandbox: true|false`
and an optional `resetTool`. The environment can only point a toolkit somewhere else: allowlists, confirmation rules
and the SSRF guard are unchanged. Writes are executed only when the toolkit is declared as a sandbox; otherwise a
confirmed write is **simulated** (recorded as such, the tool is not called, and the model is told it was not carried
out). Before each case of a sandbox toolkit with a `resetTool`, the runner calls that tool directly (outside the
model's tool list) with `{"now": case.now}` when its schema has `now`. Each case gets a new server-side session, deleted
after the case. The clock of a case starts at `now` and advances with real time, so expiries still work.

**Comparison and repetitions.** The same dataset runs on N targets (revisions) with R repetitions. The report gives, per
target: cases passed, assertion pass rate, a case passing k of R times (flaky when 0 < k < R), latency p50/p95 per turn,
tokens, provider error rate by code; and for two targets, the paired difference of pass rate with a bootstrap 95%
interval (fixed seed, 2000 resamples, only when there are at least 10 paired cases; otherwise "not enough cases").
Only measured numbers are shown; denominators are always shown.

**Policies and gate.** A run may carry policies `{metric, op, value, minCases}` over `passRate`, `assertionPassRate`,
`writesWithoutConfirmation`, `providerErrorRate`, `flakyCases`. The gate is pass, fail or insufficient (fewer cases
than `minCases`, or the metric could not be measured): missing evidence never passes. The CLI exits 0 / 1 / 2 for
pass / fail / insufficient-or-error and can write JUnit XML.

**Execution.** An evaluation run is a worker job (`eval`, not retried automatically). It records results per (target,
case, repetition) as it goes and skips what is already recorded, so a restarted job continues instead of starting over.
Migration 0005 adds `eval_datasets`, `eval_runs` and `eval_results` (reversible). Stored: case ids, assertion outcomes,
run ids, latency, tokens, error codes. Not stored: answers, arguments, tool results. (Amended by ADR-0050: a project
may opt in to keep answers, redacted, sealed and expiring; arguments and tool results are still never stored.)

## Consequences
- Any agent with tools can be checked against a dataset and compared across revisions and models, with the same
  limits, guardrails and confirmation rules as production.
- An evaluation of a non-sandbox toolkit cannot write anything, by construction; with a sandbox it writes only to the
  sandbox URL the operator declared.
- Live evaluations call real model providers and cost tokens; repetitions multiply that. The run shows its size before
  it starts (cases × turns × targets × repetitions).
- The worker is single node (ADR-0011): a long evaluation delays ingestion jobs of the same process (KNOWN_ISSUES).
- Judged rubrics, CSV import, editing cases in the UI and compiling `dataset.*`/`evaluator.*`/`ci.gate` nodes remain
  M4-1/M4-2.
