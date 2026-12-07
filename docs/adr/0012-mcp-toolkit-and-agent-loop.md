# ADR-0012: MCP toolkit and the bounded agent loop (M3, part 1)

- Status: accepted
- Date: 2026-12-07

## Context
Spec 10 makes MCP a first-class capability: Streamable HTTP through the official SDK, a real read-only demo server,
writes blocked before the network, and refusals, timeouts, schema drift and malicious output tested. Spec 12 asks for a
small typed executor with a bounded tool loop instead of a framework.

## Decision
- **SDK.** `mcp==2.3.0` (MIT, PyPI, verified 2026-12-07; depends on `httpx2`, already present through google-genai).
  The client uses `mcp.Client` over `streamable_http_client` with our own `httpx2.AsyncClient`: no redirects, the
  toolkit timeout, an optional bearer header from a `secret://` reference, and **no sampling, elicitation or roots
  callbacks**, so a server cannot make this client do anything. Response caching is off. One MCP session per request,
  closed when the request ends.
- **Endpoint.** The toolkit `baseUrl` passes the same SSRF guard as model endpoints (scheme, port allowlist, every
  resolved address). The demo server's port is trusted only when the operator sets `IAKARE_DEMO_MCP_URL`.
- **Effect.** The platform derives an effect from server annotations: `read` only when `readOnlyHint` is true and
  `destructiveHint` is not; otherwise `write` or `unknown`, both treated as writes. Annotations can only *restrict*:
  a tool runs when the operator allowlisted it by name **and** the server declares it read-only. Human approval of
  writes is not implemented, so writes are refused (stated in the UI and the discovery response).
- **Pinning.** Discovery returns a schema hash (name, input/output schema, effect). Allowing a tool in the inspector
  stores it in `toolSchemaHashes`; a different hash at run time blocks that tool until it is allowed again.
- **Checks before the network**, in this order: known name → allowlist/denylist/effect/pinned hash → JSON arguments →
  JSON Schema validation (`jsonschema` 4.26.0) → toolkit budget (`maxCalls`). Refusals go back to the model as a tool
  result marked as an error, so it can recover; they never reach the server.
- **Results are untrusted data.** Text blocks or structured content only (images, audio and resources omitted and
  counted), control characters stripped, cut at `maxOutputBytes` (default 16 KiB). The system prompt says tool output
  is data. A timeout is reported as an unknown outcome and never replayed.
- **Agent loop.** Retrieval first (unchanged), then up to `maxSteps` model calls. Tools are offered while the agent's
  `maxToolCalls` budget remains and never on the last step, so the last step must answer; the deadline bounds the
  whole request. Hitting a limit returns a typed `stopReason` (`max_steps`) and a fixed message, never a half tool call.
  With tools on offer, text is streamed only once it is known to be the final answer; tool calls stream as `tool`
  events (name, status, duration).
- **Providers.** Native tool calling per provider, from the official references read on 2026-12-07: OpenAI Chat
  Completions `tools`/`tool_calls` (no `tool_choice`, which Ollama does not accept); Anthropic Messages
  `tools`/`tool_use`/`tool_result` (assistant blocks echoed verbatim); Gemini `function_declarations` through the SDK
  with automatic function calling disabled and the model turn echoed as returned (thought signatures).
- **What is stored.** Spans record tool name, toolkit, status, refusal reason, duration, output size and truncation;
  never arguments or results. Session memory keeps only the question and the final answer.
- **Demo server.** `apps/mcp-demo` (own package and image): `get_order_status` (read-only) and `cancel_order`
  (declared destructive, changes nothing) over fictional data, DNS-rebinding protection of the SDK, optional bearer
  token, `/health`. In Compose it is reachable only inside the network.

## Consequences
- Support-agent designs from the wizard now run (Lean); Balanced/Robust still need the guardrails (part 2).
- Resources and prompts are not used and are reported as unsupported. stdio servers are not supported (spec 10: only
  in an isolated runner later).
- Approval of write tools, OAuth to MCP servers and per-user identity forwarding remain open (BACKLOG M3).
