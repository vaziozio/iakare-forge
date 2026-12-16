# ADR-0057: Application-key rate limit shared by every API replica

- Status: accepted
- Date: 2026-12-15
- Amends: ADR-0051 (rate per key)

## Context
ADR-0051 limits each application key to `ratePerMinute` requests. The limiter kept a sliding window in the memory of
each API process. With one replica that is the limit as promised. With N replicas behind a load balancer each one
counted on its own, so a key of 60 per minute could make about 60 × N. The production package (ADR-0053) and the
runbook listed this as a gap before running several API replicas.

## Decision
- **The counter lives in the database the API already uses**: PostgreSQL in production, SQLite locally. There is no
  new service. Redis was the alternative: the job queue already does without it (ADR-0011), and the packaged
  installation would gain a stateful service to run, secure and back up.
- **Table `app_key_usage`**: one row per key and UTC minute (`minute` = floor(Unix time / 60)) with a count. It has no
  tenant and no row-level security, like `browser_sessions`, because it is read while the key is authenticated,
  before its tenant is known. Migration 0023, reversible.
- **Each request:**
  1. increments this minute's row with one atomic upsert (`INSERT … ON CONFLICT DO UPDATE … RETURNING count`);
  2. reads the previous minute's count;
  3. estimates the last 60 seconds as `previous × (60 − seconds into this minute) / 60 + current`.

  This is a sliding-window counter. A fixed window would let twice the rate through around a minute boundary, and a
  log of every request would cost a row per request.
- **Over the limit:** 429 with `Retry-After`, the seconds until one more request fits. The request is taken back out
  of the count, so a client that waits is not locked out by its own refused attempts.
- **Housekeeping.** The worker's hourly purge deletes rows older than the previous minute.
- The check runs in the same short transaction that authenticates the key: one upsert and one read per request.

## Consequences
- Two API processes on one PostgreSQL let through exactly the key's rate between them. A test runs two apps on one
  database, and a test runs 40 simultaneous checks from 8 threads for a rate of 10: exactly 10 pass. Two real
  replicas were checked on PostgreSQL as the application role.
- The estimate assumes requests were spread evenly over the previous minute. It can be off by a few requests near a
  boundary, never by a whole extra window.
- The replicas' clocks decide the minute, so they must be synchronised (NTP), as they already must be for token
  expiry.
- One more write per key request. At high request rates the row of a busy key becomes a hot row; if that shows in a
  load test, a cache in front (for example Redis) can take this place behind the same function.
- The studio's planner cache and limits and the online scoring queue are still per process (KNOWN_ISSUES).
