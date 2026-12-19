# ADR-0058: Connect only to an address the SSRF guard checked

- Status: accepted
- Date: 2026-12-19
- Closes: BACKLOG M2-F3

## Context
The SSRF guard resolves the host of a user-supplied endpoint and refuses blocked addresses. The HTTP client then
resolved the name again to connect. A hostile DNS server can answer a public address to the guard and an internal one
to the client (DNS rebinding). Checking before every request made the window small; it did not close it.

## Decision
- **One resolution per request, and the connection goes to its result.** A transport (`iakare_runtime.pinning`)
  resolves the name, checks every address with the same rules as the guard, and connects to one of them.
- **The server sees the same request.** The `Host` header keeps the name, and TLS sends it (SNI) and verifies the
  certificate against it. This uses public features of httpx and httpx2 only.
- **Where:** OpenAI-compatible models, MCP servers, parser services and rerankers. OpenAI, Anthropic and Gemini have
  fixed hosts, and Qdrant, the identity provider and the trace backends are set by the operator: they are unchanged.
- **Several addresses:** IPv4 first, then the next one when a connection fails, up to four. Nothing was sent before a
  failed connection, so trying again is safe. The attempts share the connect timeout.
- **An outbound proxy from the environment (`HTTPS_PROXY`, `NO_PROXY`) is still used.** The proxy resolves the name
  and connects, so the platform cannot pin the address there: the proxy must restrict destinations. The guard's check
  before the request still runs.

## Consequences
- A name that changes after the check is refused, or never reaches the new address. Tests use real local servers,
  for both libraries, with and without TLS.
- Addresses are tried one after the other, not in parallel as the library did before: a host whose first address does
  not answer takes longer to connect.
- `IAKARE_ALLOW_PRIVATE_ENDPOINTS=true`, the default for local model servers, still allows private addresses. Pinning
  does not change which addresses are allowed.
