# ADR-0052: A conversation belongs to its caller, and *Ask as* is on record

- Status: accepted
- Date: 2026-12-15
- Completes: ADR-0032 phase A3, with ADR-0051

## Context
ADR-0051 bound pending actions to the credential and end user that proposed them. Two gaps remained:
- **Memory and session values were bound only to the session id.**
  - Two callers of the same design that knew one session id shared that conversation's memory and values.
  - For example, two application keys, or one key used for two end users.
  - So did the studio and an application.
  - The session id is random and long, so this was hard to exploit, but nothing enforced it.
- ***Ask as* left no trace.** A studio user who ran a request as another end user (to test document access) produced
  a run that named only that end user.

## Decision
**Owner of a conversation.**
- Memory turns (`session_turns`), session values (`session_values`) and pending actions (`pending_actions`, since
  ADR-0051) record their owner, `<credential>|<end user>`:
  - the credential is the studio user, `app-key:<id>`, or `eval` for evaluations;
  - the end user is the principal the request ran as.
- A request reads and writes only its owner's rows. Another owner with the same session id starts an empty
  conversation; it sees nothing, and nothing tells it the session id is in use.
- Deleting a conversation (`DELETE /runtime/v1/apps/{id}/sessions/{sid}`) deletes only the caller's own rows.
  - The retention job deletes every owner's rows.
  - So does an evaluation cleaning up its sessions.
- Rows written before this change have no owner and are no longer read. Open conversations restart once; the
  retention job removes the old rows.

***Ask as*.**
- A request from a person (studio or OIDC user) that runs as another end user records:
  - `runs.impersonated_by`, the person;
  - an audit event `run.ask_as` (actor: the person; detail: end user, version, status).
- This also covers failed runs.
- It applies in local mode too: there, `local-user` asking as `ana` is recorded the same way.
- Application keys are not *Ask as*. Their asserted end user is recorded with the key (`runs.app_key_id`,
  ADR-0051).
- The run detail and run list return `principal`, `impersonatedBy` and `appKeyId`. The Runs view has a **Caller**
  column: `app key · ana`, `local-user as ana` (highlighted), or the user.
- *Ask as* still goes through `/runtime/v1`, not through `/api/v1` as ADR-0032 first wrote. It is the same request
  either way, and the record is what the ADR asked for.

**Storage.** Migration 0021 adds `owner` to `session_turns` and `session_values`, and `runs.impersonated_by`
(reversible).

## Consequences
- A session id is no longer enough to read or continue someone else's conversation, or to decide their action.
- Every test of document access done as someone else can be found in the audit log.
- A channel that changes the end user mid-conversation gets a new conversation, which is the safe reading of a
  different user.
