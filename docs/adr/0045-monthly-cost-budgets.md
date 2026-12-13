# ADR-0045: Monthly cost budgets per tenant, project and design

- Status: accepted
- Date: 2026-12-12

## Context
ADR-0026 enforces two budgets: `maxCostUsd` for one run, and `runtime.maxDailyEvaluationCostUsd` for evaluation
spend per day. Neither one bounds what production costs in a month, and neither one sits above a single design.

A business plans its spend per month and per organisation unit, so the limit has to apply at three levels:
- the whole tenant;
- one project (a team or product);
- one design (an app).

Reaching the limit has to stop the spending, not only report it. People also need to know before the limit is reached,
and what to change to avoid it.

The same constraints as ADR-0026 hold:
- **A call's cost is known only after it returns.**
- **Some models have no price,** and a money limit cannot be checked against them.

## Decision
- **Scopes and nesting.** A budget is set on a `tenant`, a `project` or a `stack` (one design). Budgets nest:
  - A project's limit is at most its tenant's.
  - A design's limit is at most its project's, or its tenant's when the project has none.
  - Raising a child above its parent is refused (409), and so is lowering a parent below a child (409).
  - A run is checked against every budget in its chain: design, project and tenant.
- **What counts.** A budget's spend for the month is:
  - the estimated cost (ADR-0022) of every run in scope, from every source (`request`, `eval`);
  - plus the judge cost of every score.

  It is counted in the budget's calendar month, in the budget's own IANA time zone (default UTC). Timestamps stay in
  UTC; only the month boundary moves. The spend is an estimate from the dated price table, never a provider invoice,
  and the API says so (`estimated: true`).
- **On reaching the limit (`onReach`).**
  - **`block`.** A new run is refused before any model call once the month's spend has reached the limit.
    - Production requests get 429, with detail `monthly_cost_budget: …`.
    - An evaluation run is refused at start (409). A running evaluation stops before its next case execution.
    - Online judging is skipped with reason `monthly_cost_budget`.
    - The innermost spent budget names the refusal.
  - **`alert`.** Only alerts are raised. Nothing is refused.
- **Fail closed.** Under a `block` budget, a run whose answering model or fallbacks have no price is refused with 422
  and `budget_unverifiable`: a cost that cannot be estimated cannot be counted. An online judge with no price is
  skipped with the same reason. An `alert` budget never refuses.
- **Overshoot.** The check runs before a run, and a run's cost is known only after it returns. So the spend can pass
  the limit by the runs already in flight when it was reached. Reserving an estimate per run before it starts would
  close that gap. That is a follow-up, not done here.
- **Alerts.**
  - **Threshold alerts.** Each fraction in `thresholds` (default 50%, 80%, 100%) raises an alert once per budget and
    month.
  - **Forecast alert.** It is raised once per month when the projection ends above the limit before the limit is
    reached.
    - The projection is the spend so far divided by the share of the month gone. It is a straight line: it does not
      model weekly patterns.
    - It is computed only after 10% of the month has passed. Earlier, it is mostly noise.
    - The forecast also gives the day the limit would be reached at the current rate (`exhaustsOn`).
  - **When alerts are evaluated.** On every check and every read.
  - **Where alerts go.** They are recorded in `budget_alerts` with figures only, and logged as a warning. They are
    read through `GET /api/v1/budgets`. **They are not delivered to a channel** (e-mail, webhook, chat): that needs
    an outbound integration with its own secrets and is a follow-up.
- **Cost drivers and opportunities.** `GET /api/v1/budgets/{id}/drivers` breaks the month's spend down by design,
  version, model and source, with a share for each. It also lists opportunities found by fixed rules. Each one has a
  rule name, a severity, a subject, evidence and a suggestion:
  - `forecast_over_limit`: the month will end above the limit.
  - `spend_without_estimate`: runs or judge calls with no price, so the spend shown is low.
  - `evaluation_share`: evaluation and judging are more than 40% of the spend.
  - `concentration`: one design is more than 60% of the spend.
  - `large_context`: a model with at least 20% of the spend whose runs average more than 6,000 input tokens and at
    least 8× more input than output.
  - `cheaper_target_as_good`: in a design's latest finished evaluation with at least 20 cases per target, a target
    at no more than half the cost per case passed at least as many cases as a costlier one.

  The rules only read figures. Each suggestion is data for a person to act on. Nothing is changed automatically: no
  model switch, no change to the design. Switching models is a design decision, backed by an evaluation.
- **Who may do what.**
  - A tenant budget shows the whole organisation's spend, so only a tenant-wide admin may read or set it (the role
    that holds `secrets:manage`).
  - A project or design budget may be set by the project's admins (`project:manage`), and read by anyone with a role
    in the project (`stack:read`).
  - Every change is audited.
- **Storage.** Migration 0016 adds two tenant tables with row-level security, and an index on runs by tenant and time:
  - `cost_budgets`, one per scope;
  - `budget_alerts`, unique per budget, month, kind and threshold.

## Consequences
- A tenant can cap its monthly spend and know before it is reached. Production stops at the limit instead of growing
  the bill.
- Blocking is coarse: every request of a design in scope is refused until the month turns or the limit is raised.
  Falling back to a cheaper model at the limit was considered and left out on purpose. It would change answers
  without an evaluation behind the change, so the drivers report suggests it with evidence instead.
- Each check reads the month's runs in scope. The new index keeps this cheap at the current volumes. Volume beyond
  that would read the run rollups (ADR-0042) for closed days.
- Out of scope, recorded as follow-ups:
  - reservation before a run, to close the overshoot;
  - alert delivery to a channel.
- The studio shows the budgets of a design above its Runs view, through `GET /api/v1/budgets/for-design/{stack_id}`:
  its own budget, its project's and its tenant's. For each, it shows the spend bar with the forecast mark and the
  alerts, a form to set the budget, and the drivers report.
