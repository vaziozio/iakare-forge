# ADR-0061: People vote on evaluation answers; votes never decide a gate

- Status: accepted
- Date: 2026-12-23
- Builds on: ADR-0018 (offline evaluation), ADR-0023 (judge), ADR-0050 (kept answers)

## Context
Every verdict of an evaluation comes from a deterministic check or from a judge model. Nobody can record that they read
an answer and found it good or bad, so there is no way to tell whether the automatic verdicts match what people think.

## Decision
- **What a vote is.** Thumbs up or down on one turn: evaluation run, target, case, repetition and turn. A thumbs down may
  carry a reason from a fixed list: `incorrect`, `incomplete`, `unsupported`, `wrong_action`, `unclear`, `other`.
  There is no free text: it could carry personal data.
- **Only on an answer that can be read.** Voting needs the kept answer (ADR-0050), not expired and not empty. Otherwise
  the API answers 409 and the studio shows the buttons disabled with the reason.
- **One current vote per person and turn; nothing overwritten.** Each change is a new row (`up`, `down` or `cleared`)
  with a version number, who and when (UTC). The highest version is the current vote. Sending the current vote again
  adds nothing. A vote can be withdrawn after the answer expired.
- **Votes outlive answers.** They hold no text, so expiry and "Stop and delete" do not remove them. They are deleted
  with their run.
- **Votes decide nothing.** Results, gate, JUnit, release evidence and judge scores do not read them.
- **Agreement is shown as counts.** Over current votes, up is compared with pass and down with fail, against:
  - the turn's **checks**: every assertion of the turn, the rubric included;
  - the **judge**: the turn's `task_success` label only. Faithfulness and relevance answer other questions.

  A turn without that verdict is not compared, and with nothing compared the agreement is null, never 0%.
- **Access.** `PUT /api/v1/stacks/{id}/eval/runs/{runId}/feedback` needs `stack:edit`, like reading the answers.
  `GET` on the same path needs `stack:read`. Each change is audited (`eval.feedback`).

## Consequences
- The number of votes is shown beside the agreement. A few votes on hand-picked cases are not a measure of the judge.
- The studio shows the automatic verdict next to the answer, so a vote is not blind and may lean towards it.
- Votes on real requests (test chat, client apps through an app key) are not covered: those runs keep no text, and an
  app key must be limited to its own runs. That is the open part of M4-19.
- Migration 0025 adds `eval_feedback` with row-level security (reversible).
