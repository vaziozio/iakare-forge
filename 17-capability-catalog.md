# 17 — Catálogo de capabilities e maturidade
Todos os itens são planejados; M indica milestone alvo, não status atual. Registry deve expor implemented apenas após teste de contrato; planned não executa. Usuário pode usar node composite ou atômico. Cada capability tem contratos, adapter, required inputs, credentials, security, probes, license, operational limits e metrics.

| Família | MVP M0–M5 | M6+ / expansão |
|---|---|---|
| Models | Gemini, OpenAI, Claude, OpenAI-compatible private endpoint, embeddings | Vertex, Bedrock, Azure, native Ollama/vLLM, multimodal, routing policies |
| Toolkits | MCP HTTP client/server demo, tool allowlist, function calling | stdio runner, OAuth delegation, REST toolkit builder, custom MCP server templates |
| Ingestion | upload PDF/TXT, parser, recursive chunker, metadata/ACL | OCR, tables, S3/GCS/Azure, DB, web, CDC, semantic chunking |
| Knowledge | Qdrant, versioned KB, dense retrieval, citations | pgvector, Pinecone, Weaviate, OpenSearch, Neo4j, hybrid, BM25, MMR, reranker, Graph RAG |
| Orchestration | bounded agent, deterministic DAG, session memory | LangGraph/ADK/Pydantic AI adapters, multi-agent, durable workflow, long-term memory |
| Reliability | timeout, retry, rate limit, cancellation, budget, queue | cache optimization, circuit breakers advanced, autoscaling, multi-region |
| Security | auth, tenant isolation, ACL, schema, tool approvals, redaction | OIDC/IAM federation, ABAC, DLP, red-team packs, compliance reports |
| Observability | OTLP, Langfuse, Datadog export | Phoenix, MLflow, Opik, Grafana, additional read/write APIs |
| Evaluation | dataset, offline/online, deterministic metrics, Ragas/DeepEval subset | human feedback, adversarial suites, drift, custom sandboxed metrics |
| Operations | local/existing deploy, plan/apply/verify, CI gate, audit | OpenTofu cloud modules, private connector, drift/reconcile, enterprise policies |
| UX | infinite canvas, wizard, subgraphs, templates, playground | signed marketplace, collaborative editing, advanced optimizer |

Prioridade de adapters baseada em demanda e compatibilidade, não quantidade de logos. Não confundir modelo cloud via API com provisionar cloud. BYOK/BYOB, self-hosted e private endpoints devem preservar data boundaries. Custom provider interface não significa suporte universal a qualquer protocolo: adapter explícito e capability probe obrigatórios.
