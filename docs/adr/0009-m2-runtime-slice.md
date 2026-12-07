# ADR-0009: M2 vertical slice and the runtime package

- Status: accepted
- Date: 2026-12-07

## Context
M2 (roadmap, BACKLOG M2-1…M2-8) must turn a design into something that runs: documents → index → retrieval with ACL
→ model → answer with citations, invoked on an immutable revision. The core package must stay framework- and
network-free (ADR-0001).

## Decision
- New package `packages/runtime` (`iakare_runtime`) holds everything that talks to the outside world: model and embedding
  adapters, Qdrant index, PDF/TXT parsing, chunking, secrets crypto, SSRF guard, RAG assembly and the executor. The API
  depends on it; the core does not.
- Pinned, licence-checked dependencies (verified against installed code and official docs on 2026-12-07):
  `google-genai==3.7.0` (Apache-2.0), `qdrant-client==1.20.0` (Apache-2.0) with server `qdrant/qdrant:v1.20.3`,
  `pypdf==7.3.0` (BSD-3-Clause), `cryptography==51.0.1` (Apache-2.0 OR BSD-3-Clause), `httpx==0.29.0` (BSD-3-Clause).
- Model adapters: Gemini through the official SDK; OpenAI, OpenAI-compatible and Anthropic through plain HTTP (httpx)
  against their documented REST endpoints (Anthropic: `Authorization: Bearer`, `anthropic-version: 2026-10-21`, no
  `temperature`, which that version removed). All share one typed result/error contract (401/403/429/5xx/timeout/
  malformed mapped to `ErrorCode`).
- Executable graph shape in M2: `runtime.http → agent.bounded → runtime.response`, the agent depending on a model and
  optionally on `retrieval.dense` (→ `vector.qdrant` + `embedding.provider`) and `memory.session`. The bounded agent
  runs **without tools** (one retrieval + one model call); a connected toolkit is reported as `unsupported` (M3).
  Any other node on the serving path blocks invocation with an explicit reason. Nodes reachable only through
  telemetry edges are listed as `notExecuted`, never silently claimed.
- Invocation always runs an immutable revision (release isolation): changing the model means a new revision.
- Status: components with an adapter and passing contract tests become `executable: true`, `status: experimental`.
  A component becomes `implemented` only after a live smoke test against the real provider/service passes.
- Identity: local mode has no authentication. Retrieval ACL is enforced against a *principal* sent as
  `X-Iakare-Principal` (default `local-user`). This demonstrates and tests ACL filtering; it is **not** authentication
  (KNOWN_ISSUES, M5).
- Sizes are measured where possible (token usage from providers, latency). The context budget uses an explicit
  approximation of 4 characters per token, labelled as such.

## Consequences
Runnable today: chat and document Q&A designs without guardrails/tools. The wizard marks which candidates can run now.
