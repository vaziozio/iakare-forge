# 04 — Registry e integrações

## Plugin contract
Manifest JSON Schema: id, version, category, displayName, description, documentationURL, capabilities[], ports[], configSchema, credentialSchema (reference only), deploymentModes, supportedRegions(optional), constraints, healthProbe, adapterVersion, license, dataHandling, compatibilityVersion. Manifest is data; no arbitrary shell or Python execution from uploaded manifest. Built-in adapters explicitly registered; future marketplace signed and reviewed.

Python interfaces (conceptual):
```python
class ModelAdapter(Protocol):
    async def probe(self, connection): ...
    async def discover_models(self, connection): ...
    async def infer(self, request, context): ...
class TraceAdapter(Protocol):
    async def probe(self, connection): ...
    async def read(self, cursor, filters): ...
    async def write_score(self, result): ...
class Evaluator(Protocol):
    def describe(self): ...
    async def evaluate(self, example, judge, context): ...
class Provisioner(Protocol):
    async def plan(self, spec, observed_state): ...
    async def apply(self, approved_plan): ...
    async def verify(self, operation): ...
```
Each operation returns typed success/error, retryability, external IDs, capability support and sanitized diagnostics. Probes low-cost and time-limited; paid probes opt-in. Normalize 401/403/429/timeouts; preserve request IDs without secrets. Cache capability discovery with expiration. Rate limits per credential/project/provider; circuit breaker and concurrency cap.

## Integration priorities
| Component | MVP | Later |
|---|---|---|
| Model providers | Gemini API, OpenAI, Anthropic Claude, OpenAI-compatible endpoint | Vertex AI, Azure OpenAI, Bedrock, native Ollama/vLLM adapters |
| Observability | Langfuse read/write scores where supported; OTLP ingestion/export; Datadog OTLP routing + capability-checked read API | Phoenix, Opik, MLflow, Grafana, more Datadog features |
| Evaluators | deterministic Python metrics; Ragas and DeepEval subset via pinned adapters | custom sandboxed metrics, human queues |
| Datasets | CSV/JSONL upload, synthetic demo, trace-to-dataset curated | external datasets and version sync |
| Alerts | signed generic webhook | Slack, Teams, PagerDuty |
| Deploy | Docker Compose reviewed local templates / existing connections | OpenTofu cloud modules |
| CI | CLI + GitHub Actions example | GitLab CI, other systems |

Verify current API endpoints, SDKs, authentication and limitations against official documentation before implementation; no invented uniform feature coverage. LiteLLM can provide normalized inference for supported providers, but keep abstraction independent and adapter tests. Gemini wizard default, user can select Claude/OpenAI/custom independently of app or evaluation judge. Support separate model refs for architecture planner, production model and judge; no implicit transfer of production data to planner.

## Cloud and private endpoint
Cloud provider is not model provider: allow cloud metadata (AWS/GCP/Azure/other), region, auth strategy, deployment account, network route. MVP models via API keys/custom endpoint; cloud IAM/OIDC integration in V1. Private endpoint requires base URL, protocol (OpenAI-compatible initially), model identifier, authentication mode (none/bearer/custom headers restricted), timeout, TLS configuration, network reachability. vLLM or Ollama may expose compatible APIs, feature parity not assumed. Test model discovery if supported, otherwise explicit ID. Support streaming, embeddings, structured output, tool calling, context length and pricing only if verified or user-declared with provenance. No public proxy to private networks. For hosted control plane, use outbound customer-side connector with mTLS in future; local deployment may reach explicitly allowed private hosts.

## Trace normalization
Canonical Span: trace_id, span_id, parent_id, timestamps, kind, app/environment, model/provider, status, input/output reference, token usage, cost estimate/actual, tool name, retrieval items, metadata, schema version, source backend. Mapping preserves source-specific attributes namespaced. Use OpenTelemetry conventions pinned to a version and OpenInference compatibility mapping; avoid dropping information needed for evaluation. Separate ingestion mode (push OTLP vs pull API), cursor and watermark. Dedup, backfill with bounded range, sync lag indicators. Do not loop exported scores/traces into ingestion; mark origin and hop count.

## Credential setup
UI collects credentials once via TLS, stores secret reference, displays masked identifier and last test time only. Separate key scopes for read, write, model and deploy; least privilege. Rotate/revoke, audit references. For customer-managed existing integration, never create resources implicitly. Connection test states distinguish authentication, connectivity, permission and capability failure.


## Adapters de aplicação (v2)
Interfaces adicionais: DocumentLoader.load, Parser.parse, Chunker.split, Embedder.embed, VectorStore.upsert/query/delete, Retriever.retrieve, Reranker.rank, ToolGateway.discover/invoke, AgentRunner.run, MemoryStore.read/write, Guardrail.check, RuntimeNode.execute. Todos recebem ExecutionContext com tenant, project, run, deadline, budget, cancellation e identity. Contratos com typed errors e testes de conformidade. MVP: PDF/texto, chunking recursivo, embedding de provedor configurado, Qdrant, dense retrieval, MCP Streamable HTTP, agente limitado, memória de sessão, guardrails determinísticos. Cloud IAM, BM25/hybrid, reranking, adapters de frameworks e serviços adicionais entram progressivamente segundo 17. Ferramentas externas são capabilities descobertas, nunca inventadas pelo planner.
