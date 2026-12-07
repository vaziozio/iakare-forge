# 18 — Demo integrada e critérios de aceite
Cenário: agente de atendimento consulta documentos de políticas fictícias e status de pedidos em MCP demo real. Corpus sintético versionado com PDFs/TXT e ACLs de dois usuários; dataset de perguntas com IDs relevantes e respostas esperadas; MCP server local read-only retorna pedidos sintéticos de banco separado. Nenhum dado de cliente real. Configurar Gemini ou outro provider com chave real opcional, além de fixture determinística claramente identificada para CI.
## Sequência demonstrável
1. Fresh clone e Compose; health de cada serviço. Wizard recebe requisitos, volume, orçamento, arquivos/metadata e serviços; oferece arquitetura candidata com evidências e unknowns.
2. Abrir canvas, expandir Enterprise RAG e Agent Toolkit, editar model provider, validar edge incorreta e corrigir. Exportar/importar YAML; secrets ausentes.
3. Ingerir corpus, publicar índice, consultar documento permitido; verificar página/citation e negar documento de outro usuário.
4. Descobrir MCP tools, autorizar read-only, executar consulta de pedido; tentativa de write e prompt injection bloqueadas. Testar timeout e limite de steps.
5. Invocar endpoint runtime via API/CLI; trace real correlaciona retrieval, inference, tool e policy. Ver dados no dashboard e Langfuse configurado; Datadog optional M5.
6. Rodar offline em dataset fixado; online em amostra de requests; métricas com status, denominador, versões e custo. Regressão intencional falha gate; falta de evidência não passa.
7. Compiler exporta plan local; aprovação exata e verify; alteração de spec invalida approval. Restart preserva estado e releases.
## Matriz de aceite
| Área | Evidência |
|---|---|
| IR/canvas | round-trip, semantic hash, subgraph expansion, invalid ports |
| Wizard/harness | schema output, unknowns, deterministic diagnostics, candidate diff |
| RAG | actual indexing/query, citations, ACL, deletion, index version |
| MCP | actual discovery/invoke, schema validation, forbidden writes, no duplicate side effects |
| Runtime | real endpoint, bounded loop, cancellation, release isolation |
| Models | live opt-in probe and contract tests for supported providers, explicit fixture labels |
| Evals | versioned datasets, metric provenance, sampling/dedup, failing CI gate |
| Ops | approval hash, local deploy, health, failure handling, no secrets export |
| Security | tenant isolation, SSRF, parser limits, tool injection, no unauthorized egress |

Evidence artifacts: test reports, sanitized traces, measured benchmark with hardware/config/date, screenshots/video, ADRs and support matrix. SLOs and cost savings are targets until measured. Do not claim production ready based on local smoke. Release blockers: critical security issue, fake integration represented as real, broken core flow, undocumented setup or missing acceptance evidence.
