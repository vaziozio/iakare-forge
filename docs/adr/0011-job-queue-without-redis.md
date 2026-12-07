# ADR-0011: Database job queue instead of Redis for M2

- Status: accepted (deviation from BACKLOG M2-4, revisit in M4)
- Date: 2026-12-07

## Context
BACKLOG M2-4 asked for a worker with Redis and a transactional outbox. Ingestion and reindex are the only
asynchronous work in M2.

## Decision
- Jobs are rows in a `jobs` table written in the same transaction as the document they belong to (transactional
  outbox without a broker). A unique `idempotency_key` makes enqueueing idempotent.
- A worker loop inside the API process claims one job at a time with a conditional update
  (`status: queued → running`), so a second worker cannot take the same job.
- Bounded retries (max 3) with exponential backoff, only for retryable errors (`rate_limited`, `unavailable`,
  `timeout`). A job that is `running` for longer than its lease is re-queued after an API restart.
- Redis is not added: it would be a new moving part without a second consumer.

## Consequences
Single-node only; ingestion shares CPU with the API. M4 (isolated workers) moves the loop to its own process using the
same table, then evaluates a broker.
