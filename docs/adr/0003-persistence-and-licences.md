# ADR-0003: Persistence (PostgreSQL + SQLite for dev/test) and dependency licences

- Status: accepted
- Date: 2026-12-07

## Decision
- SQLAlchemy 2 + Alembic. PostgreSQL 17 in Docker Compose. SQLite allowed for local dev and unit/integration tests
  (`EVALMESH_DATABASE_URL`). JSON columns use `JSON` with a `JSONB` variant on PostgreSQL.
- Drafts live on `stacks` (mutable, `draft_version` used as ETag / `If-Match`); revisions are immutable rows in
  `stack_revisions`. All rows carry `tenant_id` (single `local` tenant until auth lands in M5).
- Timestamps stored in UTC.
- psycopg 3 is LGPL-3.0: used as an unmodified, dynamically imported library — compatible with the project's
  Apache-2.0 licence. Re-review before any binary redistribution.

## Consequences
PostgreSQL-specific features (RLS) are deferred to M5; CI runs integration tests against both SQLite and PostgreSQL.
