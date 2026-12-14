# ADR-0050: Evaluation answers can be kept, per project, sealed, redacted and for a few days

- Status: accepted
- Date: 2026-12-14
- Amends: ADR-0018 ("Not stored: answers, arguments, tool results")

## Context
The evaluator keeps verdicts, reasons without values and run ids (ADR-0018). That keeps personal data out of reports,
but when a case fails nobody can read what the agent said. They have to replay the case in the Run panel, and the
answer may differ the second time. Golden sets often hold personal data: receipts with a CPF, cases that check a private
document stays private.

## Decision
- **Opt-in per project, off by default.** A project admin (`project:manage`) sets
  `PUT /api/v1/projects/{id}/eval-transcripts {"keepDays": 1..90}`; the change is audited.
- **Frozen per run.** The setting in force when a run starts is stored in the run. Changing it later does not change
  what that run keeps, and runs started before opting in kept nothing.
- **Evaluation turns only.** Real requests (`/runtime/v1`, the Run panel, online scoring) never keep their text.
- **What one turn keeps:**

  | Kept | Never kept |
  |---|---|
  | Question and answer, after the guardrail's PII redaction (e-mail, phone, card, CPF, SSN), cut to 1,000 / 3,000 characters | Tool arguments and tool results |
  | Stop reason, tools by name, the action proposed by tool name | Retrieved passages |
  | Citations by file and page | |
  | How many identifiers of each kind were redacted | |

- **Sealed at rest** like secrets and long-term memory (ADR-0043): one data key per turn, wrapped by the secrets master
  key. Without a master key the setting cannot be turned on, and kept turns cannot be read.
- **Expiring.** Each turn has `expires_at` (UTC). Expired turns are not served, and the worker's retention pass deletes
  them. They are also deleted with their run.
- **Stopping deletes.** `DELETE /api/v1/projects/{id}/eval-transcripts` turns it off and deletes every kept turn of the
  project's runs; the audit records how many.
- **Reading.** `GET /api/v1/stacks/{id}/eval/runs/{runId}/transcripts?caseId=&target=` is for editors and admins
  (`stack:edit`), not viewers, and each read is audited (`eval.transcript.read`). Reports, the gate, JUnit and exports
  are unchanged: they never carry answers.
- **The Quality screen** shows the setting (admins can change it) and, for runs that kept answers, a "Show answer"
  button next to each case.

## Consequences
- A failed case can be read as it happened, without a replay, within the retention window.
- Redaction is pattern-based: it reduces exposure, it does not prove an answer is free of personal data. That is why the
  feature stays opt-in, short-lived, sealed, audited and limited to editors.
- Migration 0019 adds `projects.eval_transcripts` and `eval_transcripts` with row-level security (reversible).
