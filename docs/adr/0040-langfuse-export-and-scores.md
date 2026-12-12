# ADR-0040: Langfuse export, redacted content and score write-back

- Status: accepted
- Date: 2026-12-12

## Context
ADR-0019 exports run traces over OTLP with an allowlist of counts, names and codes. Langfuse can take them, but it
shows them poorly:
- every observation is a plain span;
- there is no model name or cost per call;
- there is no session;
- there is no input or output;
- the judged scores (ADR-0021) arrive as span events that Langfuse does not read as scores.

Teams that use Langfuse want each conversation's turns together, the question and answer next to the trace, and the
platform's online and offline scores where they review runs. That must not export personal data by default or let a
backend outage touch a run.

## Decision
- **A dedicated exporter** (`RunTraces.langfuse_otlp`), configured by the operator with:
  - `IAKARE_LANGFUSE_URL`, `IAKARE_LANGFUSE_PUBLIC_KEY` and `IAKARE_LANGFUSE_SECRET_KEY` (secret, never logged);
  - `IAKARE_LANGFUSE_CONTENT`, either `none` (the default) or `redacted`.

  It runs alongside the generic OTLP exporter (`TraceSinks`). Only it adds Langfuse's attributes, checked against
  https://langfuse.com/integrations/native/opentelemetry on 2026-12-12:
  - `langfuse.observation.type`: agent for the root, then generation, tool, retriever, embedding, guardrail, or span;
  - `langfuse.observation.model.name`;
  - `langfuse.observation.cost_details` from the dated price table, per call and per provider (ADR-0039);
  - `langfuse.trace.name`, `.tags` and `.metadata.*`;
  - `langfuse.observation.level`;
  - `langfuse.session.id`.

  It uses Langfuse's OTLP endpoint `/api/public/otel/v1/traces` over HTTP/protobuf, with Basic auth (public:secret)
  and `x-langfuse-ingestion-version: 4`.
- **Ids.** These were verified on Langfuse 4.97.0 because the docs do not state them. The Langfuse trace id is the
  OTel trace id, which is the run id. The observation id is the span id. Scores therefore target the run's root
  observation, whose span id is derived from the run id (ADR-0021).
- **Session pseudonym.** It is an HMAC-SHA256 of stack and session id. The key is derived from
  `IAKARE_SECRETS_MASTER_KEY`, which never leaves the API. Session ids can be phone numbers, so a plain hash could be
  reversed. With no master key, no session is exported.
- **Content, opt-in.** With `redacted`, the question and answer go on the root observation. They always pass through
  the platform's PII redaction, independent of the design's guardrails, and are cut to 4000 characters. These are
  never exported in either mode:
  - tool arguments and results;
  - session values;
  - retrieved passages;
  - system prompts;
  - principals;
  - provider messages.

  The redaction is pattern-based. It reduces exposure; it does not prove a text is free of personal data. The
  operator chooses `redacted` knowing that.
- **Scores.** Scores are written to `POST /api/public/scores`, one object per score:
  - Only `evaluated` metrics are sent, as `NUMERIC` with `traceId` and `observationId`.
  - The comment holds the source, judge model, prompt version and label, never the explanation.
  - The id is a UUIDv5 of run, metric, source and evaluation run, which Langfuse treats as an idempotency key.
  - Writes happen on one background thread, 3 attempts on 429, 5xx and connection errors with backoff 1 s and
    2 s. A final failure is logged without the body. Nothing waits on Langfuse and nothing fails because of it.
- **Local instance.** `infra/compose/langfuse.yml` is trimmed from the official v4.97.0 compose:
  - images pinned: Langfuse 4.97.0, ClickHouse 26.3.62.3, Postgres 17.7, Redis 7.4.7, MinIO by digest;
  - every secret required from `.env`;
  - only the UI and API published, on 127.0.0.1:3300;
  - Langfuse's own usage telemetry off; the AI gateway left out;
  - headless initialization: organization, project `iakare-runs`, key pair and first user.

  The core is MIT. The `ee/` directories are under a separate license and are not used.

## Consequences
- Verified end to end on 2026-12-12 against the local instance:
  - Two retail runs sharing one session showed up as typed observations under one session pseudonym.
  - The e-mail address in a question arrived as `[redacted email]`.
  - Per-call usage and cost appeared on the generations.
  - 24 of 24 judged scores from a 12-case evaluation were on their traces.
- Langfuse 4.97.0 runs in "events_only" mode, where the v1 trace and observation read endpoints answer 404. Reading
  uses the v2 observations and v3 scores APIs. The platform only writes, so this affects diagnostics, not the
  integration.
- Langfuse 4.98.0 was tagged on GitHub but not yet published as an image on 2026-12-12, so 4.97.0 is pinned.
- Not done: exporting the evaluation datasets or golden sets as Langfuse datasets, and reading Langfuse annotations
  back. Golden sets stay in the platform, where approvals and hashes live (ADR-0029).
