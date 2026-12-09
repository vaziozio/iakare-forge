# ADR-0027: A Runs view with a dashboard and a run table

- Status: accepted
- Date: 2026-12-08

## Context
Spec 02 asks for a Runs tab and a dashboard showing:
- volume, cost, latency and errors;
- evaluation coverage, and quality per version and per model;
- filters by interval;
- a drill-down to each run and its trace.

It also says payload is hidden by default, and an empty state is shown instead of a simulated chart.

Runs already store everything this needs, and no content: status, error code, model, revision, latency, tokens,
estimated cost (ADR-0022), source (request or evaluation), the steps, and the judge scores (ADR-0021). But the data
was only reachable in pieces:
- an unfiltered list endpoint with no UI;
- one summary card in the Evaluate panel;
- the steps of the current run in the Run panel.

## Decision
- **A Runs view per stack**, opened from the top bar beside Run. It is a full-width page, not a side panel: a
  dashboard on top and the run table below.
- **`GET /api/v1/stacks/{id}/dashboard?days=&source=`**: one aggregate, computed from stored rows.
  - Days are UTC days, and every day of the window is present: a day with no runs has zeros and `null` latency,
    never an interpolated value.
  - Per day: runs, failed, latency p50/p95, tokens, estimated cost, and the mean of each judged metric.
  - Per version and model: the same, plus the error codes.
  - Totals, and coverage: how many runs were sampled and how many evaluated.
  - Cost follows ADR-0022: a total only when every run has an estimate, otherwise the partial sum, labelled as such.
  - `source` is `request` (default: real traffic) or `eval`. They are never mixed, because offline datasets are a
    different population from real requests.
- **`GET /api/v1/stacks/{id}/runs`** gains:
  - filters: `source`, `status`, `revision`, `errorCode`;
  - a cursor `before`, the created time of the last row, for paging;
  - a larger limit, up to 200;
  - each row's judge scores (metric, status, score), so the table shows quality without one request per run.

  Without parameters it returns what it returned before, plus the scores.
- **Drill-down:** a row opens the run's steps (the existing run detail) and shows its trace id. If the operator sets
  `IAKARE_TRACE_UI_URL` (a template with `{traceId}`, for example Jaeger's `http://127.0.0.1:16686/trace/{traceId}`),
  the trace id is a link.
- **Charts are drawn with SVG in the studio**, with no chart library. Charts and the table read the same stored
  numbers, so nothing is estimated in the browser.

## Consequences
- The dashboard reads at most the runs of the window (up to 90 days) for one stack. That is fine for a local
  studio. A deployment with heavy traffic needs pre-aggregation (a follow-up, with load tests).
- No question, answer or tool data is shown or stored. A run with content stays a matter of the design
  (ADR-0020, M4-10).
