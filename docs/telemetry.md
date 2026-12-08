# Run traces with OpenTelemetry

Every run the API serves can be exported as an OpenTelemetry trace over OTLP/HTTP, with the same steps the Run panel
shows. Export is **off by default** and configured by the operator (ADR-0019, BACKLOG M4-3).

## Turn it on

| Variable | Meaning |
|---|---|
| `IAKARE_OTEL_ENDPOINT` | OTLP/HTTP base URL; `/v1/traces` is appended. Unset = no export. |
| `IAKARE_OTEL_HEADERS` | Optional `key=value,key2=value2` (the `OTEL_EXPORTER_OTLP_HEADERS` format), e.g. auth. A secret: keep it in the API's environment, never in the IR or a commit. |
| `IAKARE_OTEL_SERVICE_NAME` | `service.name` of the spans (default `iakare-runtime`). |

### Local Jaeger (Compose profile `tracing`)

```bash
IAKARE_OTEL_ENDPOINT=http://jaeger:4318 docker compose -f infra/compose/docker-compose.yml --profile tracing up -d
# UI: http://127.0.0.1:16686   OTLP/HTTP: 127.0.0.1:4318
```

Ports can be moved with `IAKARE_JAEGER_UI_PORT` and `IAKARE_OTLP_HTTP_PORT`. Running the API outside Compose, set
`IAKARE_OTEL_ENDPOINT=http://127.0.0.1:4318` (or the port you chose).

### Langfuse

Langfuse ingests OTLP over HTTP (not gRPC), self-hosted from v3.22.0:

```bash
IAKARE_OTEL_ENDPOINT=https://cloud.langfuse.com/api/public/otel       # or us.cloud…, or your host
IAKARE_OTEL_HEADERS="Authorization=Basic <base64 of public-key:secret-key>,x-langfuse-ingestion-version=4"
```

Langfuse shows the steps, models and token counts, **without input or output**: that is intended (see below).

## What a trace contains

- **Trace id = run id** (without dashes). Run detail and the invoke response carry `traceId`, so a run in the studio
  and its trace link both ways. The root span also carries `iakare.correlation_id`, the `X-Request-ID` of the API log.
- Root span `invoke_agent {agent}`: `gen_ai.operation.name`, `gen_ai.agent.id`, `gen_ai.request.model`,
  `gen_ai.provider.name`, `gen_ai.usage.input_tokens/output_tokens`, `iakare.run.id`, `iakare.stack.id`,
  `iakare.revision`, `iakare.run.status`, `iakare.citations`, and `error.type` on a failed run.
- One child span per recorded step, with its real start and end:

| Run step | Span | Notes |
|---|---|---|
| `model.generate` | `chat {model}` | provider (`gcp.gemini`, `openai`, `anthropic`; an OpenAI-compatible server gets none), tokens, provider status/code/request id on failure |
| `tool.call`, `action.execute` | `execute_tool {tool}` | `gen_ai.tool.name`, result kind, output size |
| `retrieve` | `retrieval` | top-k, hits, verified, used |
| `embed.query` | `embeddings` | the embedding provider's own vendor |
| anything else | `iakare.{step}` | guardrails, tool discovery, action proposal/simulation |

Judged scores (ADR-0021) arrive later, as spans `evaluation {metric}` that are children of the run's root span (its
span id is derived from the run id), each with the event `gen_ai.evaluation.result` (`gen_ai.evaluation.name`,
`score.value`, `score.label`, `error.type` when it failed) and `iakare.evaluation.*` provenance; never an explanation.

A failed step has status ERROR and `error.type` = the platform's error code. Pending, blocked, withheld and simulated
steps keep status OK with `iakare.status`.

## What is never exported

Attributes are copied from an allowlist of counts, names, statuses and codes. Questions, answers, prompts,
instructions, tool arguments and results, session ids and values, principals and provider error messages are not
exported (provider messages stay in the API log, sanitized). `tests/integration/test_telemetry.py` checks this on a
real booking run. Content capture for debugging is a separate, opt-in feature (M4-4).

## Limits

- Spans are built when the run ends: a run in progress is not visible yet, and a crash before the background batch
  is flushed loses them. The run row in the database stays the source of truth.
- An unreachable collector never slows or fails a run; the SDK logs the export error.
- The OTel GenAI conventions are still incubating (semantic-conventions 0.67b1); names live in one module
  (`apps/api/iakare_api/runtime/telemetry.py`) and may change when they stabilise.
