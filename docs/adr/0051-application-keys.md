# ADR-0051: Application keys for /runtime/v1

- Status: accepted
- Date: 2026-12-15
- Implements: ADR-0032 §5, phase A3, except recording *Ask as* as impersonation, which is still to do

## Context
An application outside the studio (a company chat, a WhatsApp adapter, a backend) had two ways to call a released
app:
- the `X-Iakare-Principal` development header, which only `local` mode accepts, from loopback;
- an OIDC token of a person, which ties a server to a user account.

Neither is a credential an operator can hand to an application, limit to one app, watch, and take back.

## Decision
**The key.**
- `iak_<prefix>_<secret>`: a random 12-hex-character prefix and 24 random bytes.
- Created by an operator or admin of the project (`deploy`): `POST /api/v1/stacks/{id}/app-keys`. Its body is
  `name`, `assertPrincipal` (default false), `expiresInDays` (1–365 or none) and `ratePerMinute` (default 60).
- **Shown once**, in that response. It is stored as the SHA-256 of the whole key: both parts are random, so there is
  no password to stretch. The prefix is stored to find it and to show it in lists.
- Comparison is constant-time, and an unknown prefix costs the same work as a known one.
- **Revoked, never deleted** (`DELETE …/app-keys/{id}` sets `revoked_at`): runs keep pointing at it.
- Creation and revocation are audited, with the prefix and never the secret.

**What a key may do.**
- `Authorization: Bearer iak_…`, in both auth modes. Local mode still accepts loopback clients only.
- Only on `/runtime/v1`; any `/api/v1` route answers 403. A key never reads designs, documents, evaluations, secrets
  or keys.
- Only its design: another design of the same project answers 404. The catalog (`GET /runtime/v1/apps`) lists only
  its app, and says what the key may do: `credential.assertPrincipal`.
- Internally it is a principal with no role. It holds `stack:run` and `tenant:read` for its own project and stack.

**Who the end user is** (spec 11, document access):

| Key | End user |
|---|---|
| `assertPrincipal: false` (default) | Every request is `anonymous`, who reads only documents shared with everyone. Sending `X-Iakare-Principal` is refused (403). |
| `assertPrincipal: true` | For a backend the operator trusts: it may name the end user in `X-Iakare-Principal` (no header: `anonymous`). |

Each run records the key that made it (`runs.app_key_id`), so an asserted principal can be traced to the credential
that asserted it.

**Confirmations bound to credential and end user** (closes M3-6):
- A pending write action records who proposed it, as `<credential>|<end user>`.
- Only that same pair sees, confirms, declines or supersedes it. Another key, the same key for another end user, or
  the studio get "there is no such action in this conversation", as if it did not exist.
- A session id alone no longer approves anything.
- Actions proposed before this change have no owner and cannot be decided; they expire within minutes.

**Usage and limits.**
- `last_used_at` is written at most once a minute per key.
- The list shows requests in the last 24 hours and 30 days, counted from `runs`.
- **Rate per key**: a sliding one-minute window. Over the limit the answer is `429` with `Retry-After`. The window is
  in each API process, so several processes each apply it; a shared limit needs a shared store and is noted, not
  built.

**Storage.** Migration 0020:
- `app_keys` under row-level security, with an extra `auth_lookup` policy so a key can be found before its tenant
  is known, as memberships are;
- `runs.app_key_id`;
- `pending_actions.owner`.

It is reversible.

**Studio.** Run → Release → **Application keys**: create (the key is shown once, with Copy), list (prefix, status,
end user mode, rate, usage, who created or revoked it and when), revoke.

**Example.** `examples/integration-app` takes `IAKARE_APP_KEYS` (comma-separated). It lists the app of each key and
calls each app with its own key. It sends the user only to keys that may name it. Without keys it keeps the local
development path.

## Not decided here
- Recording the studio's *Ask as* as impersonation (the rest of A3).
- Verifying an end user's own token from the application's identity provider, instead of trusting the backend's
  claim.
- Sessions bound to a key. A session id is random and at least 16 characters, and a key reaches only its own
  design; but two keys of the same design that both knew a session id could both continue it. Confirmations are
  bound; conversation memory is not yet.
- A rate limit shared across API processes.

## Consequences
- A released app can be called from another machine in `oidc` mode with a credential that is not a person.
- Keys are scoped to one app, revocable at once, and every request names its key.
- An operator decides, per key, whether the caller's word on who the user is counts.
