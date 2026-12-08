# ADR-0019: Run traces exported as OpenTelemetry

- Status: accepted
- Date: 2026-12-08

## Context
Every run already records its steps (`Run.spans`: model calls, retrieval, tool calls, actions, guardrails) without
prompts, answers, arguments or results, and the Run panel shows them. They stay inside the API's database: an operator
cannot see runs next to the rest of their system, and the online evaluation of M4-1 needs a trace to attach scores to.
BACKLOG M4-3 asks for OTLP export with the GenAI semantic conventions where they fit, the run id, trace id and the API
log's correlation id linked, no payload by default, and an optional Langfuse export.

Verified on 2026-12-08: `opentelemetry-api`, `-sdk` and `-exporter-otlp-proto-http` 1.46.1 (Apache-2.0, Python
>= 3.10); `opentelemetry-semantic-conventions` 0.67b1, whose GenAI attributes are still *incubating* (development
status: names can change). Langfuse ingests OTLP over HTTP (JSON or protobuf, not gRPC) at `/api/public/otel` with
Basic auth (`public:secret` key, base64) and maps `gen_ai.*` attributes; self-hosted from v3.22.0. Jaeger 2.23.0
accepts OTLP on 4318 and shows it on 16686.

## Decision
- **Export after the run, from the recorded steps.** The API builds OTel spans from `Run.spans` once a run ends
  (succeeded or failed), with their real start and end times. The executor is unchanged and does not depend on OTel;
  the trace has exactly the steps the Run panel shows.
- **Trace id = run id.** The run id is a UUID4 (128 bits), used as the trace id, so a run and its trace are linked
  without another column: `traceId` is the run id without dashes. The root span carries `iakare.run.id`,
  `iakare.stack.id`, `iakare.revision`, the run status (never the principal) and the request's correlation id
  (`iakare.correlation_id`, the `X-Request-ID` of the API log).
- **Mapping.** Root: `invoke_agent {agent}` (`gen_ai.operation.name=invoke_agent`, `gen_ai.agent.id`). Model step:
  `chat {model}` with `gen_ai.provider.name` (OTel's enum: `gcp.gemini`, `openai`, `anthropic`; a compatible endpoint
  is not given a provider name), `gen_ai.request.model`, `gen_ai.usage.input_tokens/output_tokens`. Tool call and
  executed action: `execute_tool {tool}` with `gen_ai.tool.name`. Retrieval: `retrieval`; query embedding:
  `embeddings`. Guardrails, action proposal/simulation and tool discovery keep the platform's names under `iakare.*`.
  A failed step has status ERROR and `error.type` = the platform's error code.
- **No payload, by construction.** Attributes are copied from an allowlist of keys whose values are counts, names,
  statuses and codes. Questions, answers, prompts, tool arguments and results, session ids, principals and provider
  messages are never exported (provider messages stay in the API log, sanitized). Attributes such as
  `gen_ai.tool.call.arguments` or `gen_ai.system_instructions` are not used. Content capture is M4-4 (opt-in, local).
- **Off by default, operator-configured.** `IAKARE_OTEL_ENDPOINT` (OTLP/HTTP base URL, e.g.
  `http://127.0.0.1:4318` or Langfuse's `…/api/public/otel`), `IAKARE_OTEL_HEADERS` (e.g. `Authorization=Basic …`,
  a secret held in the API's environment, never logged or stored) and `IAKARE_OTEL_SERVICE_NAME`. A batch processor
  exports in the background: an unreachable collector never slows or fails a run (the SDK logs the export error).
- A Compose profile `tracing` runs Jaeger 2.23.0 for local inspection.

## Consequences
- Runs appear in any OTLP backend (Jaeger, Grafana Tempo, Langfuse, Datadog through a collector) with the same steps.
- The GenAI conventions are incubating; attribute names are kept in one module and may need an update when they
  stabilise.
- Spans are created after the run, so a run still in progress is not visible in the backend, and a process crash
  before the batch flush loses those spans (the run row in the database stays the source of truth).
- Langfuse shows the steps but no input/output: that is intended, not a misconfiguration.
