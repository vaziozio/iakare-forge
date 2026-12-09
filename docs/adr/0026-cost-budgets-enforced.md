# ADR-0026: Cost budgets are enforced from the dated price table

- Status: accepted
- Date: 2026-12-08

## Context
The IR already had two budgets, and neither was enforced:
- `maxCostUsd` on the agent (`agent.bounded`), for one run;
- `runtime.maxDailyEvaluationCostUsd` on the design, for evaluation spend per day. The wizard writes it, empty.

ADR-0022 gave runs and judge scores an estimated cost from a dated price table. Enforcement was left as a follow-up.
Online judging was bounded only by a count of judge calls per day (ADR-0021), not by money.

Two facts shape the design:
- **A call's cost is known only after it returns.** Its tokens are counted by the provider, so a budget cannot stop
  the call that crosses it, only the next one.
- **Some models have no price** (local models, custom endpoints, a model missing from the table). With such a model a
  money budget cannot be checked at all.

## Decision
- **`maxCostUsd` (per run).** After each model call, the run's estimated cost so far is compared with the budget.
  - When the limit is reached and the model asked for tools, the loop stops. The run ends with stop reason
    `cost_limit` and a fixed reply in the agent's language (ADR-0024); the judge skips it like other fixed replies.
  - When the model has already answered, the answer is kept: it was already paid for.
  - A run may therefore exceed the budget by at most the one call that crossed it. The docs say so.
- **Fail closed when the budget cannot be checked.**
  - With `maxCostUsd` set and the answering model not in the price table, the run is refused before any call. It
    fails with `unsupported`, and the message says to remove the limit or use a priced model.
  - If a call reports no tokens, the cost so far is unknown, so the run stops as `cost_limit`.
- **`runtime.maxDailyEvaluationCostUsd` (per design, per UTC day).** Evaluation spend today counts:
  - the estimated cost of evaluation runs (`source = eval`);
  - the estimated judge cost of every score, online and offline.

  The spend is counted per project: an evaluation may target other stacks of the project, and its turns run on
  them. The budget is read from the design whose evaluation is scoring (online) or from the first target of an
  offline run, like its judge. It is enforced in two places:
  - **Online:** a sampled run is skipped with reason `daily_cost_budget` once today's spend has reached the budget.
    With an unpriced judge it is skipped with `budget_unverifiable`.
  - **Offline:** an evaluation run is refused at start (409) when the budget is already spent, or when the judge or
    a target's answering model has no price. While it runs, each case execution checks the budget first. Once the
    budget is spent, the remaining executions are not started; the run ends `failed`, its reason is
    `daily_cost_budget`, and the report keeps what was measured.
- Unset or `null` budgets change nothing. A budget of `0` allows nothing that costs money.
- The daily judge-call cap (`IAKARE_EVAL_DAILY_JUDGE_CALLS`) stays as an operator safety net beside the design's
  money budget.

## Consequences
- New stop reason `cost_limit`, new skip reasons `daily_cost_budget` and `budget_unverifiable`.
- A design that sets `maxCostUsd` on a local model stops running until the limit is removed. This is deliberate:
  a limit that cannot be checked is not a limit.
- Embedding calls still have no estimate (ADR-0022) and do not count towards either budget. The docs say so.
