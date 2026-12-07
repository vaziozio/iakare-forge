# 05 — Architecture Harness e recomendação

## Princípio
O LLM é planejador, não autoridade. Um candidato só contém componentes registrados e parâmetros válidos. O harness produz evidência e explicita incertezas. Não confundir validação estrutural com SLA comprovado.

## Pipeline
1. Normalize requisitos com schema (tipos, unidades, unknowns, origem e confiança). Extrair metadados locais dos arquivos; texto fornecido é não confiável, nunca instrução do sistema.
2. Resolver capabilities obrigatórias: por exemplo RAG → source, parser, chunker, embedding, index, retrieval, context assembly, model, ACL, trace com retrieval context, dataset, métricas compatíveis e policy; agente → orchestrator, model tool calling, toolkit, permissões, limites e memória quando necessária.
3. Filtrar registry por deployment, região, política, budget e capabilities. Criar templates determinísticos mínimos.
4. Enviar ao modelo escolhido apenas requisitos aprovados, templates e manifests resumidos sem secrets; saída JSON Schema: candidates[1..3], assumptions, rationale, tradeoffs, missingInputs. Limitar tokens, tempo e custo; sem ferramentas de execução.
5. Parse/validate JSON; uma tentativa de reparo limitada; fallback a template determinístico se saída inválida, identificando origem. Não inventar node IDs ou capabilities.
6. Executar checks estáticos de todos candidatos; descartar bloqueados ou marcar draft incompleto. Calcular estimativas por código. Rank apenas candidatos elegíveis por preferências do usuário; mostrar scores e componentes do score.
7. Probes opcionais, com autorização e budget, para validar conexões. Candidato escolhido vira draft; alteração manual revalida checks afetados e invalida evidências que dependem de configuração alterada.
8. Compiler transforma IR em plano determinístico e revisável; verificação pós-apply e testes de carga opcionais geram evidência distinta.

## Checks e severidade
| Grupo | Exemplos | Evidência |
|---|---|---|
| Schema/graph | tipos, IDs, portas, dependências, ciclos, required fields | estática |
| Compatibility | protocolo, cardinalidade, modelos, auth, metric inputs | manifest/probe |
| Coverage | contexto para faithfulness, labels para recall, trace para tool accuracy | estática/dataset |
| Capacity | pico, concorrência, quota, fila, workers, storage | estimativa/load test |
| FinOps | preço datado, sampling, orçamento, custos fixos e variáveis | estimativa/billing |
| Security | data egress, classificação, scopes, TLS, secret refs | policy/probe |
| Reliability | timeout, retries limitados, fallback, dedup, backpressure | estática/test |
| Deployment | credenciais, rede, health, recursos, readiness | probe/verify |
| Quality | dataset, versão de judge, thresholds, amostra suficiente | eval run |

Diagnostic: id, rule_id, severity(blocker/warning/info), status(pass/fail/unknown/skipped), node_ids, message, remediation, evidence_type, evidence_ref, observed_at, inputs_hash, expiry, estimated_vs_measured. Unknown never counts as pass. Blockers: missing required capability, unsafe data flow, incompatible edge, missing approval, unsupported apply. Unknown security mandatory blocks apply; unknown capacity may permit local demo only, explicitly. Production gate configurable fail-closed. Rules versioned and testable; custom rule DSL restricted, no eval arbitrary.

## Estimativas
- Daily requests = average QPS × 86400 (adjust traffic window); peak QPS not average. Monthly requests = daily × days. Estimate concurrency = arrival rate × mean service time (Little's Law under steady-state assumptions), not p95. Workers sized by measured throughput, target utilization and headroom; queue backlog after peak estimated by input minus service rate.
- LLM cost = sum(requests × calls per request × (input tokens × input price + output tokens × output price) / price unit). Account for cache/discount only with evidence. Evaluation cost = sampled requests × evaluator count × judge calls × token costs plus offline cases × variants × repetitions. Include provider subscription, storage, compute, egress and fixed costs separately; range for uncertain inputs, currency and timestamp. Unknown prices explicit. No static claim about latest pricing.
- Storage ≈ events/day × average stored bytes × retention days × replication/overhead factor. Estimate using measured sample if possible. Index/retrieval capacity depends on vector dimensions, metadata, index type and workload; no universal formula guaranteeing latency.
- p95: not sum of component p95 as guarantee. Record per-component budgets and end-to-end load test. Benchmark under target concurrency, with warm/cold conditions, timeout/error budget, realistic tokens and sampling. Report p50/p95/p99, throughput, errors, saturation and sample size.

## Candidate ranking
Hard constraints first. Normalize criteria only when comparable. User weights default cost .30, quality .30, latency .20, operability .20, adjustable and summing to 1. Unknown quality/latency shown as uncertain rather than scored as zero or perfect; rank using coverage and show missing estimates; allow user override with rationale. Cost/latency predictions do not constitute measured quality. Avoid hidden preference for model used by planner.

## Harness regression suite
Golden architecture requirements with expected required capabilities, invalid graph fixtures, missing context, malicious file instruction, budget exceeded, invalid provider ID, unknown price, denied egress, cycle, stale approval. Compare planner candidates against deterministic baseline; report structural success, required capability recall, constraint violation rate, repair rate, cost per recommendation and human acceptance. Repeat stochastic runs, pin model IDs and prompt versions; tests of planner use fake adapter unless live test opted in.


## Checks adicionais obrigatórios
- Embedding dimension e model fingerprint compatíveis no index/query; mudança exige reindexação explícita. ACL antes de retrieval/reranking e na montagem de contexto; evitar vazamento por cache e citações.
- Tool schema e capability real descoberta; allowlist, identidade delegada, aprovação por efeito, timeout e orçamento. Servidor MCP não confiável; descriptions e resultados são dados, não instruções.
- Subgrafo expandido sem referências órfãs; ciclos proibidos exceto loop de agente explicitamente limitado por maxSteps/deadline/budget. Dependências de deployment sempre DAG.
- Ingestão: formato, volume, retenção, versionamento, quota e capacidade de reindexação; documentos desconhecidos não enviados automaticamente ao planner.
- Runtime: entrypoint, saída, compatibilidade sync/async, limite de contexto, streaming, cancelamento, retries e idempotência; verificar fallback preserva tool support, região, política e dados.
- Testes: queries com ground truth, ferramentas read-only reais e side effects simulados, trace correlation, falhas de index/model/MCP, tenant isolation. Separar diagnóstico estrutural, probe, estimativa, benchmark e SLO observado.
