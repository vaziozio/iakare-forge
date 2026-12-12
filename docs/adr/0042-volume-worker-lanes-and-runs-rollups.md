# ADR-0042: Volume — worker lanes, a separate worker process, and pre-aggregated Runs view

- Status: accepted
- Date: 2026-12-12

## Context
The retail example had 16 documents and 100 golden cases. At real volume, three limits showed up:
- **One FIFO worker loop.** An evaluation queued behind a bulk upload waited for every document.
- **The Runs view read every run in its window on each request.** Its cost grows with traffic.
- **Nothing had been measured** with thousands of documents or hundreds of concurrent requests.

## Decision
- **Worker lanes.** `IAKARE_WORKER_LANES` (default `ingest,reindex:2;eval:1`) groups job kinds into lanes, each with a
  number of loops. A loop claims only its lane's kinds. Every kind must be in exactly one lane, and the API refuses to
  start otherwise. Claims stay conditional updates (ADR-0011), so no job runs twice across loops or processes. One loop
  per process runs the retention purge.
- **A separate worker process.** `python -m iakare_api.worker [--lanes …]` runs lanes with the API's settings. Start
  the API with `IAKARE_WORKER_ENABLED=false`, or give each process the lanes it serves. A process may serve a subset,
  for example `--lanes "ingest,reindex:4"` for an ingestion-only worker.
- **Concurrent collection creation.** Two ingestion loops writing the first documents of a design race to create its
  Qdrant collection. The loser's 409 is now treated as "already exists", and the dimensions are checked. This was found
  by the volume run below and is covered by a test against a real Qdrant server.
- **Runs view pre-aggregation.**
  - A UTC day that ended more than 1 hour ago (`GRACE`) is read from `run_rollups`: one row per day, source, version
    and model, plus a marker row for each materialized day. Rows are computed from the runs the first time a view
    needs the day.
  - Open days are still read run by run.
  - Figures are mergeable sums, so days, versions and the window total are merges of the same groups. Cost keeps
    ADR-0022: the total is null when any run is unpriced.
  - Latency percentiles come from a log histogram with 2% buckets. The value shown is the upper bound of the bucket,
    at most 2% above the exact value. The API says so in `latencyMs.resolution`, for open and closed days alike.
  - Rollups are derived data. A version bump in the stored format recomputes them.
  - Migration 0014 adds the table, with row-level security on PostgreSQL, and an index on
    `runs(stack_id, source, created_at)`.
- **A generated volume set** (`examples/orders-mcp/volume/generate.py`): 2,000 product sheets and 1,000 tickets,
  deterministic, labelled as generated.

## Measurements (2026-12-12, this machine)
Setup:
- SQLite, a local Qdrant, Ollama embeddings on GPU, and the TEI reranker on GPU.
- `gpt-6-luna` through the OpenAI API.
- A copy of the retail design: hybrid retrieval, reranker, long-term memory.

Results:
- **Ingestion:**
  - Uploading 2,000 sheets took 18.3 s (8 client threads).
  - Indexing 2,016 documents took 57.6 s with the default lanes (two ingestion loops), about 35 documents per second.
  - A 12-case evaluation started on another design while 957 ingestion jobs were still queued. It was claimed 0.6 s
    after it was created and finished in 71 s, with 12 of 12 passing.
  - One document failed with the Qdrant 409 described above. It was retried after the fix.
- **1,000 generated tickets, 16 concurrent clients, one turn each:**
  - Every ticket returned HTTP 200, with no failed runs.
  - It took 87.9 s, or 11.4 requests per second.
  - Client latency was p50 1.18 s, p95 2.23 s and p99 3.35 s.
  - The estimated model cost was $0.277.
  - The answer contained the expected text in 367 of 367 policy tickets and 331 of 331 product tickets. The product
    answers are in one of the 2,000 sheets. This is a substring check, not a judged score.
  - Online scoring sampled 10% of the requests. Some scores were interrupted when the API was restarted afterwards and
    are marked so.
- **Golden set (100 cases) over the 2,020-document corpus:**
  - passRate 98/100, faithfulness 0.985, recall@K 1.0, MRR 0.99, no writes without confirmation; the gate passed.
  - The previous run over 16 documents (ADR-0038) had passRate 94/100, faithfulness 0.957 and recall 1.0.
  - The two failures are cancellation cases where the model did not propose `cancel_order`. Retrieval is not involved.
- **Runs view, 90-day window, synthetic rows in a throwaway database:**

  | Runs in the window | Before (every run) | First view (materializes 89 days) | Later views |
  |---|---|---|---|
  | 10,000 | 168 ms | 153 ms | 9 ms |
  | 100,000 | 1,844 ms | 2,002 ms | 20 ms |

## Consequences
- The 1,000-ticket run is one machine and one provider. It is not a capacity figure for a deployment: the database was
  SQLite and the model the main latency.
- A day's rollup does not change after the grace period. A score written later for an older run is not reflected,
  and neither is a deleted run. Deleting a day's rollup rows makes the next view recompute that day.
- Uploads still live in the database, and there is no priority or per-tenant fairness within a lane.
