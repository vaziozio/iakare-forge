# ADR-0059: `Idempotency-Key` on the control plane's POST endpoints

- Status: accepted
- Date: 2026-12-19
- Closes: BACKLOG M1-D6

## Context
A client that gets no answer to a POST cannot know whether it took effect. Sending it again can create a second stack,
start a second paid evaluation or queue a second reindex. Spec 03 asks for idempotency keys on mutating operations.

## Decision
- **The `Idempotency-Key` header** (the IETF draft's name; quoted or not, 1-200 visible ASCII characters, optional).
  The same key with the same request runs once for 24 hours; repeats get the first response, with
  `Idempotency-Replayed: true`.
- **The key is reserved before the endpoint runs**, in its own transaction, by inserting a row whose primary key is
  the tenant, the caller and the key's SHA-256. Of two simultaneous requests one inserts; the other gets 409.
- **How the first request ended decides what a repeat gets:**

  | First request | Repeat with the same key |
  |---|---|
  | succeeded | the stored status, body and `ETag` |
  | refused with a 4xx (nothing changed) | runs: the key was freed |
  | still running, failed with a 5xx, or the process died | 409: check whether it took effect, then use a new key |

  A repeat after an unknown result is never run: that could do the work twice.
- **One key, one request.** The method, path, query, body and *Ask as* user are part of its fingerprint; another
  request with the key gets 422.
- **Endpoints opt in**, after their permission check, so a caller who lost access gets no stored response. Supported:
  create a project, create or import a stack, save a version, upload a dataset, start an evaluation, create, approve
  and apply a release plan, verify an operation, retry a document, reindex, and grant a role.
- **Every other POST refuses the header with 400.** Ignoring it would let a client believe a repeat is safe. These are:
  - application keys: the response holds the key, which is shown once and never stored;
  - `invoke`: the response holds the question's answer, and runs store no content. A confirmed write already runs
    once (ADR-0017);
  - document upload: already idempotent by content;
  - reads and suggestions (validation, wizard, golden-set draft, discovery), cancel and sign-out.
- **PUT, PATCH and DELETE are unchanged**: they set or remove, and drafts use `If-Match`.
- **Table `idempotency_keys`** (migration 0024, reversible) under row-level security. The stored responses hold only
  what the database already has in the clear. The worker's hourly purge deletes rows after 24 hours.

## Consequences
- A request with a key costs two more short transactions; without one, nothing changes.
- A request with a key needs a `Content-Length` (411 otherwise), because its body is read whole to compare it.
- The studio and the CLI (`iakare eval`, `plan`, `apply`, `verify`) send a new key with each supported POST and send it again,
  with the same key, only when no answer came: the connection failed, or a proxy answered 502/504 without a problem
  document. Two more attempts, after 0.5 s and 1.5 s in the studio, 1 s and 3 s in the CLI. An answer from the API
  (even 5xx, or 409 for a request not finished) is never repeated: it is shown.
