# ADR-0020: Run content in traces, decided by the design

- Status: proposed
- Date: 2026-12-08

## Context
ADR-0019 exports every run as an OpenTelemetry trace with counts, names, statuses and codes only. The rule is fixed in
code and the export is switched on by the operator (`IAKARE_OTEL_ENDPOINT`); the design has no say. Teams that
operate an AI application need its content in their trace backend: the prompts sent, the answer, the retrieved
passages, the tool arguments and results (e.g. Langfuse's input/output, which is empty today by design).

The IR already models this choice: the `telemetry.otlp` node has `redactPayloads` (default `true`), and the wizard
adds that node with `redactPayloads=true`. But the node is `planned` and not executable, so setting it to `false`
changes nothing. Specs 02 and 06 ask for payload hidden **by default**, which allows an explicit opt-in. Spec 08 and
AGENTS.md exclude secrets from telemetry without exception. Runs do not keep their content today: the spans that
ADR-0019 exports are built after the run from steps that hold no content, so content would have to be captured while
the run executes.

## Decision (proposed)
- **The design decides.** A `telemetry.otlp` node connected to the serving path with `redactPayloads=false` turns on
  content export for runs of that saved version. With `redactPayloads=true` (the default), or with no telemetry node,
  ADR-0019's behaviour is unchanged. The node becomes executable for this: it configures the run's export and never
  sits on the request path.
- **Content follows the flow, without the platform rewriting it.** The content exported is what the run actually
  handled at each step: if the design has an input or output guardrail with PII redaction, the redacted text the model
  received; if it has none, the platform does not add redaction of its own. The OTel GenAI attributes are used
  (input and output messages, system instructions, tool call arguments and results), so Langfuse and other backends
  show them as input/output.
- **Never exported, whatever the design says:** secrets and secret references' values, API keys, provider
  credentials, auth headers. Session values bound to tool arguments are content, not secrets, and follow the design.
- **Egress consent.** Retrieved passages come from private documents filtered by ACL. When content export is on and the
  telemetry endpoint is outside the user's network (e.g. Langfuse Cloud), the harness requires the same explicit egress
  consent as a hosted model; without it the version cannot be saved as runnable. This is a recorded consent, not a
  silent block.
- **The wizard suggests, it does not impose.** When the user declares PII or private documents and enables content in
  traces, the wizard recommends an input/output guardrail with PII redaction and explains why; the user can decline.
- **Bounded size.** Each content attribute is truncated at a documented limit, with a flag when truncated.
- M4-4 (debug capture) stays separate: local, encrypted, expiring, never exported. This ADR is about export chosen by
  the design.

## Consequences
- An operator sees real prompts and answers in their own backend when the design asks for it, with a visible
  decision in the IR, its hash and its review.
- More sensitive data leaves the API: the trace backend becomes part of the data's trust boundary, which the egress
  consent and the design review make explicit.
- The executor has to keep per-step content in memory until the export, which adds memory per run.
- Tests to write: nothing exported with the default; content exported with `redactPayloads=false`; redacted text when
  a guardrail is present; no secret ever exported; egress consent required for an external endpoint; truncation.
