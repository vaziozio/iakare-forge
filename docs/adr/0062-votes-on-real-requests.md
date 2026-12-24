# ADR-0062: The person who asked votes on a real answer

- Status: accepted
- Date: 2026-12-24
- Builds on: ADR-0061 (votes on evaluation answers), ADR-0051 (application keys), ADR-0052 (*Ask as*), ADR-0021 (online evaluation)

## Context
ADR-0061 covers evaluation answers, which are kept, so anyone who may read them can vote later. A real request keeps no
question and no answer. Only the person who asked has read the answer, at the moment it was shown.

## Decision
- **Who votes: only the caller that made the request.** The same application key and end user; in the studio, the same
  user, asking as the same person. For anyone else the answer is 404, as if the run did not exist. A run therefore has
  one voter and one current vote.
- **An application key that does not name its users** makes every request as `anonymous`. Its vote is the application's
  word for whoever was in front of it: the application must send only the run id it received for that person.
- **Route.** `PUT /runtime/v1/apps/{stackId}/runs/{runId}/feedback` with `{"vote": "up" | "down" | null, "reason": …}`,
  permission `stack:run`. `runId` comes in the invoke response. The reasons are those of ADR-0061, only with a thumbs
  down, and there is no free text. Votes count towards the key's rate limit.
- **What can be voted on.** A real request that succeeded. A failed one has no answer (409). An evaluation turn is
  voted on in Quality (404 here).
- **Nothing overwritten.** Each change is a new row in `run_feedback` with a version (`up`, `down` or `cleared`); the
  highest is the current vote. Repeating the current vote adds nothing. The rows are the record of who and when, since
  the run names its caller; there is no second entry in the audit log for each end user's click.
- **Where votes are seen.** The run's row and detail in *Runs*, and the online summary, as counts over the succeeded
  requests of the window. Votes from the studio's test chat and from applications are counted apart: the first are
  mostly the team's own.
- **Votes decide nothing.** No gate, release evidence or judge score reads them, and no agreement with the judge is
  computed: online judges score faithfulness and relevance, which is not the question a person answers.

## Consequences
- A thumbs down does not show what was asked or answered. It points to a run: its version, model, steps and trace.
- Few people vote, and those who do are not a random sample. The count is always shown with the number of requests.
- Runs made as someone else before ADR-0052 did not record who asked, so they cannot be voted on.
- Migration 0026 adds `run_feedback` with row-level security (reversible). Rows are deleted with their run.
