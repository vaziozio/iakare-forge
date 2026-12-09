# ADR-0025: The judge sees the previous turn and what the agent did; a failed rubric says why

- Status: accepted
- Date: 2026-12-08

## Context
Two findings from the OpenAI evidence run (ADR-0021 judge, `gpt-6-luna`):
- **The judge scored a correct turn 0.** The user answered "não" to a proposed booking, and the agent said it would
  not book. Every deterministic check passed, but the judge gave faithfulness 0/2 and answer relevance 0. The judge
  received only that turn: the question "não" is meaningless without the agent's proposal before it. The faithfulness
  prompt also did not show what the agent did, so "the booking was not made" could only be checked against the
  platform note in the evidence.
- **A failed rubric gives no reason.** The judge replies only `pass` or `fail`, and the content is not stored
  (ADR-0021), so three rubric failures could not be explained.

## Decision
- **Previous turn as context.** The judge input gets the previous exchange of the same session: the user's last
  question and the agent's last answer, as stored in the session memory. It is sent as a `CONVERSATION BEFORE` block
  for every judged metric, marked as context, not as the thing to assess. It is held in memory only, like the rest of
  the judge input, and never stored. Without a memory node there is no previous turn and nothing changes.
- **What the agent did, for faithfulness too.** The `DID` block (tools called, a decision on an action and its
  outcome, a proposed action), today only given for rubrics, is also given to the faithfulness judge. It counts as
  evidence for claims about what the agent did.
- **A failed rubric says why, from a closed list.** The rubric reply may add `reason`, one of:
  - `missing_information`
  - `incorrect_information`
  - `wrong_action`
  - `missing_action`
  - `off_topic`
  - `not_verifiable`

  It is stored as the score's reason and shown in the report: "the judge found the rubric not met
  (missing_information)". Free text from the judge is still never stored. A missing or unknown reason keeps the label
  with reason `unspecified`; it never fails the score.
- The prompt version becomes `judge-v2`, and metric versions stay `@1`. Scores keep their prompt version, so v1 and v2
  scores are told apart.

## Consequences
- Judge requests grow by one short block (the previous turn, capped like other fields).
- Scores from `judge-v1` and `judge-v2` are not directly comparable. The summary already lists the prompt version per
  score.
