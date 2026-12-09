# ADR-0024: The agent's reply language, and fixed replies in it

- Status: accepted
- Date: 2026-12-08

## Context
In the OpenAI evidence run, a salon agent spoke Portuguese, but every reply the platform writes itself was in English:
- no evidence ("I could not find this in the documents available to you.");
- the input check blocking a request;
- an answer withheld by the output check;
- the step limit.

A user who confirmed an action a second time also got the no-evidence sentence. The action had been refused correctly
("already handled"), but the model was still called and the system prompt told it to "reply exactly" the English
no-evidence sentence when the sources had no answer.

The UI is English by default and ready for i18n (AGENTS.md). That covers the studio, not what an agent says to its own
users, which belongs to the design.

## Decision
- **`language` on the agent** (`agent.bounded`): `en` (default) or `pt-BR`, versioned with the revision like `timezone`.
  It sets two things:
  - the platform's fixed replies, from one catalog in the runtime (`iakare_runtime/messages.py`);
  - a line in the system prompt asking the model to reply in that language. The "reply exactly" no-evidence
    sentence is given in the same language.
- **The language is not detected from the question.** A short "não" or "ok" is ambiguous, and the design is the
  source of truth. The wizard does not set `language` yet (follow-up).
- **A no-evidence answer is recognised in every catalog language**, so a model that answers in English despite the
  setting still gets the no-evidence treatment (stop reason, output check exemption).
- **A decision on an action that was not applied** (no such action, expired, already handled) gets a fixed reply in
  the agent's language, without calling the model. It has a new stop reason, `action_refused`; the judge skips it like
  other fixed replies. The decision outcome (`action.status = refused` with its reason) is unchanged.
- **What follows a "no" is a choice of the design: `afterDecline` on the agent** (`agent.bounded`, versioned with the
  revision). `ask` (default): in the turn where the user declines, write tools are not offered and a call to one is
  refused ("ask what they want before proposing another"); the next turn may propose again. Found live: after "não"
  the model proposed the same booking again. `allowNewProposal`: the agent may propose another write in that turn
  (for example a different time); it still runs only after the user confirms it. Only an exact "no" or the Decline
  button is a decline; "não, prefiro às 15h" is an ordinary turn.
- **An applied decision is grounding for the output check.** A reply about a declined, executed, simulated or failed
  action has no citation and may have no tool call, and was withheld under `requireCitations`; the decision itself is
  the fact it reports. A claim with no decision and no source is still withheld.
- Only these two languages for now. A new one is a catalog entry plus a test that every key has a text.

## Consequences
- Designs without `language` behave as before, in English.
- `action_refused` is a new value in `stopReason`: the runtime response, evaluation datasets (`expect.stopReason`)
  and the studio types accept it.
