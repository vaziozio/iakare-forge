# 03 — Arquitetura e contratos

## Componentes e fronteiras
- Web: React, TypeScript, React Flow (@xyflow/react), TanStack Query, editor de YAML, forms derivados de JSON Schema. Estado de edição local com autosave e optimistic concurrency.
- API: FastAPI, Pydantic, SQLAlchemy/Alembic; REST versionada /api/v1; OpenAPI como contrato para gerar cliente TS.
- Core Python: IR, registry, capability resolver, compiler, policy engine independentes de FastAPI, testáveis via CLI.
- Worker: Celery/Redis para jobs de recomendação, probes, avaliação e execução de planos. Outbox transacional para despacho; consumidores idempotentes; dead-letter lógico e retry com backoff.
- Data plane: OTLP collector, adaptadores de leitura/escrita e avaliadores. A aplicação do cliente não depende da disponibilidade da interface gráfica. Avaliação online assíncrona por padrão.
- PostgreSQL: metadados, versões, resultados e auditoria; armazenamento de traces brutos desabilitado por padrão. ClickHouse somente quando volume medido justificar. Secrets em backend dedicado ou criptografia envelope com chave externa para ambiente local.

```mermaid
flowchart TD
  UI[Canvas / Wizard / Dashboard] --> API[Control plane API]
  API --> DB[(PostgreSQL)]
  API --> CORE[IR / Registry / Compiler / Harness]
  CORE --> Q[Job Queue]
  Q --> W[Isolated Workers]
  W --> LLM[Model adapter]
  W --> OBS[External observability adapters]
  W --> EVAL[Evaluation engines]
  APP[Instrumented user app] --> OTEL[OTLP Collector]
  OTEL --> OBS
  OTEL --> W
  EVAL --> DB
  EVAL --> OBS
```

## Monorepo
```
apps/web/
apps/api/
packages/core/              # Python package evalmesh_core
packages/connectors/        # Model, telemetry, evaluator, deploy adapters
packages/cli/
packages/schemas/           # JSON Schema generated from canonical IR
infra/compose/
infra/templates/            # Reviewed deployment templates
examples/demo-rag/
examples/demo-agent/
tests/{unit,contract,integration,e2e,load,security}/
docs/{adr,architecture,integrations,runbooks}/
.github/workflows/
```

## IR canônica
StackSpec (v2, extensão em 13): apiVersion, kind, metadata(id/name/project/environment/revision), requirements, nodes[], edges[], policies[], runtime, layout, provenance. Node: id, componentRef(name+version), config typed by manifest, credentialRefs, deploymentMode(existing/local/managed), enabled. Edge: id, source(node/port), target(node/port), kind(data/dependency/control/telemetry). Layout coordinates are excluded from semantic hash; secrets never inline. Version manifest and evaluator definitions; schema migration explicit with changelog. Canonical JSON sorting, hash SHA-256; revision increments on semantic or layout edits; approvals bind to semantic hash plus resolved plan and target environment.

Port contracts include schema URI, semantic type, direction, cardinality, sensitivity, sync/async protocol. Examples: inference.request.v1, inference.response.v1, trace.span.v1, trace.batch.v1, dataset.example.v1, evaluation.result.v1, alert.event.v1. Do not silently coerce incompatible ports; adapter node required. Registry snapshot pinned to revision to ensure reproducibility.

## Persistence
Tables: tenants, users, memberships, projects, environments, stacks, stack_revisions, registry_versions, credential_refs, connections, validation_runs, diagnostics, plans, approvals, operations, jobs, datasets, dataset_versions, dataset_items, eval_definitions, eval_runs, eval_results, trace_index, policy_decisions, audit_events. All scoped rows include tenant/project IDs where applicable. Unique (tenant,project,external_trace_id,source) for dedup; result dedup includes evaluator version and run ID. Use FK constraints and indexes for project/time/status. Dataset contents private; retention and deletion propagate to local derived storage; external deletions capability-dependent.

## API surface
- GET /registry/components; GET /registry/components/{id}/{version}
- POST /projects; GET /projects/{id}/stacks; POST /stacks; GET /stacks/{id}/revisions/{rev}; PUT /stacks/{id}/draft with If-Match; POST /stacks/{id}/revisions
- POST /stacks/import; GET /stacks/{id}/export?revision=...
- POST /recommendations (requirements, preferences, allowed provider reference); GET /jobs/{id}; POST /jobs/{id}/cancel
- POST /connections; POST /connections/{id}/probe; DELETE /connections/{id}; never return raw secrets
- POST /validations (stack revision, checks); GET /validations/{id}
- POST /plans; POST /plans/{id}/approve; POST /plans/{id}/apply; GET /operations/{id}; POST /operations/{id}/verify
- POST /datasets; POST /datasets/{id}/versions; POST /evaluation-runs; GET /evaluation-runs/{id}/results
- POST /telemetry/ingest (authenticated normalized events); GET /metrics/series; GET /policy-decisions
- SSE /jobs/{id}/events with polling fallback; pagination cursor; structured RFC 9457 style errors with correlation ID. Mutating operations accept idempotency keys.

## State and execution
Draft → immutable revision → validation → plan → approved → applying → verifying → applied/degraded/failed. Design may continue on newer draft while run references immutable old revision. Invalidated plan cannot apply; expire approval and credentials changes require re-probe. Retries never rerun completed external action without checking state. Use locks per environment and record before/after external identifiers. Partial failure shows completed actions, failed step, compensation availability. Never label rollback guaranteed.


## Extensão v2: application data plane
Adicionar `packages/runtime`, `packages/retrieval`, `packages/mcp`, `packages/agents`, `packages/composition`. Runtime serve API de aplicação independente do control plane; workers distintos para ingestão, avaliações e deploy. PostgreSQL guarda metadados; object storage local guarda documentos autorizados; Qdrant guarda vetores e ACL. Redis para filas e cache; não usar cache compartilhado entre tenants. Runtime carrega apenas revision aprovada e registry pinado. Publicar `/runtime/v1/apps/{id}/invoke`, `/runs/{id}`, `/knowledge-bases/{id}/ingestions`, `/toolkits/{id}/discover`, `/toolkits/{id}/probe`, `/runs/{id}/approvals`. Acrescentar knowledge_bases, document_versions, ingestion_jobs, index_versions, toolkit_snapshots, tool_invocations, agent_runs, run_steps, sessions, runtime_releases. Subgrafos e edges v2 conforme 13. A revisão de aplicação não é o mesmo que execução individual.
```mermaid
flowchart LR
 UI[Canvas/Wizard] --> IR[IR + registry]
 IR --> H[Harness]
 H --> C[Compiler]
 C --> R[Runtime release]
 D[Documents] --> I[Ingestion worker]
 I --> V[(Vector store)]
 U[Request] --> R
 R --> A[Agent]
 A --> V
 A --> M[MCP gateway]
 A --> L[Model gateway]
 R --> O[OTLP collector]
 O --> E[Evaluation workers]
 O --> B[Observability backends]
```
