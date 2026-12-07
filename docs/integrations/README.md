# Integration support matrix

Status values: **planned** (design-time only, cannot execute), **experimental**, **implemented** (contract tests pass).
An integration becomes `experimental`/`implemented` only with a registered adapter and contract tests (ADR-0005).

| Component | Category | Status | Target |
|---|---|---|---|
| Google Gemini (`model.gemini`) | model | planned | M2 |
| OpenAI (`model.openai`) | model | planned | M2 |
| Anthropic Claude (`model.anthropic`) | model | planned | M2 |
| OpenAI-compatible endpoint (`model.openai-compatible`) — vLLM/Ollama/private | model | planned | M2 |
| Embedding model (`embedding.provider`) | embedding | planned | M2 |
| Qdrant (`vector.qdrant`) | vector store | planned | M2 |
| Upload / PDF-text parser / recursive chunker / indexer / dense retriever | ingestion, retrieval | planned | M2 |
| HTTP entrypoint / response | runtime | planned | M2 |
| MCP toolkit, Streamable HTTP (`toolkit.mcp-http`) | toolkit | planned | M3 |
| Bounded agent, session memory, input/output guardrails | agent | planned | M3 |
| OTLP collector, Langfuse | telemetry | planned | M4 |
| Evaluator bundle, faithfulness evaluator, JSONL dataset, threshold policy, CI gate, signed webhook | evaluation | planned | M4 |
| Demo trace source (synthetic fixture) | source | planned | M4 |

Vertex AI, Bedrock, Azure OpenAI, native Ollama/vLLM adapters, Datadog, Phoenix, pgvector and others are roadmap items
(spec 17) and intentionally **not** in the registry until work starts, to avoid presenting logos as capabilities.

Before implementing any adapter: verify the provider's current official API docs, SDK version and licence, record them in
an ADR, and add sanitized contract fixtures (401/403/429/5xx/timeout/malformed).
