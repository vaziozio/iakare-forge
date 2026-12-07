# 06 — Runtime, avaliações e provisionamento

## Compiler e provisionamento
Compilar StackSpec em DeploymentPlan com operações tipadas, ordenadas por dependências, parâmetros resolvidos (secret refs), impacto, permissões, custo estimado, hash e precondições. Separar connect_existing, configure_local, start_worker, configure_export, verify; nenhuma operação de delete default. MVP exporta Compose gerado a partir de templates versionados e oferece CLI local para executar após aprovação. Não montar Docker socket no servidor web. V1 usa executor dedicado com OpenTofu, remote state seguro e locking; plan real antes de apply, allowlist de módulos, credenciais temporárias. Reconcile compara desired/observed state; detectar drift e propor plano, nunca corrigir sem aprovação. Backup e compensações por operação; não destruir recursos existentes ao desconectar.

## Execução online
App → SDK/OTLP ou pull API → normalize/redact → dedup → sampling → queue → evaluators → store results → optional export scores → policy → alert. Sampling determinístico por hash de trace_id, estratificado opcionalmente por ambiente/versão/erro; registrar probabilidade de inclusão. Avaliação fora do caminho crítico. Rate limit, bounded queue, backpressure, drop policy com contador, replay controlado e DLQ. Usar watermark para spans incompletos; avaliar quando trace fecha ou timeout, marcar partial. Não alterar comportamento de app por falha de judge. Orçamento por projeto/dia e por execução, hard cap com reserva estimada antes da chamada e reconciliação após consumo. Retry limitado, sem duplicate scoring. Distinguir sampled, eligible, evaluated, skipped, failed.

## Execução offline
Upload CSV/JSONL com schema e preview; criar dataset versionado imutável com input, expected_output opcional, contexts opcionais, relevant_doc_ids opcionais, tags, source e consentimento. Separar dataset de calibração e holdout. Replay via endpoint autorizado ou avaliar outputs já armazenados; nunca executar uma ação real de agente com efeito externo por padrão. Sandbox/stubs para ferramentas. Executar baseline e candidate sobre mesmos casos; congelar judge, parâmetros, métrica, dataset e seed quando suportado. Registrar per-case score, rationale redigida, erro, latência, custo, versão. Comparar paired differences e intervalo bootstrap quando amostra permitir; reportar cobertura, missingness e limitações. Transformar falhas reais em casos revisados, deduplicados, sem contaminar holdout.

## Catálogo de métricas
| Métrica | Inputs mínimos | Tipo / observação |
|---|---|---|
| Latency, error rate, token usage, cost | spans, usage, price source | determinística; custo pode ser estimado |
| Recall@k, Precision@k, MRR, NDCG@k | ranked doc IDs e relevance labels | determinística; não inferir ground truth inexistente |
| Exact match, F1 | output e reference | determinística, normalização versionada |
| Faithfulness | answer e retrieved context | judge/engine; não prova verdade factual |
| Answer relevance | query e answer | judge/engine |
| Answer correctness | answer e expected answer | judge/engine |
| Context relevance | query e context | judge/engine |
| Task success | goal e final state ou rubric | rule/judge/human |
| Tool accuracy | tool calls, expected calls/schema | determinística para schema; semântica opcional |
| Loop rate | ordered spans / repeated actions | heuristic versionada |
| PII leakage | content e policy | detector; falsos positivos/negativos |
| Prompt injection | input/output e detector/rubric | sinal de risco, não garantia |

MVP entrega latency/error/token/cost, recall@k/MRR/NDCG, exact match, faithfulness e answer relevance; demais progressivos. MetricSpec: id/version, input schema, output scale/direction, execution type, allowed modes, dependencies, judge config, aggregation, failure policy, cost estimate. Result: score nullable, status, rationale optional, evidence IDs, engine and judge versions, timestamps, cost, trace/dataset IDs. Não equiparar scores de Ragas/DeepEval ou judges diferentes sem calibração; versionar mudança de escala. LLM judges sujeitos a bias e prompt injection, usar delimitadores, output estruturado, rubric e revisão humana amostral.

## Policies e CI
Policy: metric_ref, filter, aggregation, window, threshold, comparator, min_samples, missing_data behavior, severity, action. Example: faithfulness mean >= .90 over 100 eligible sampled cases, min_samples=50; missing data → insufficient evidence, no green. Compare offline baseline with candidate, maximum regression tolerance configurable; fail CI on missing required evidence. CLI exit 0 pass, 1 policy fail, 2 invalid/error/insufficient evidence; JSON/JUnit report. GitHub Actions sample uses secret refs and dedicated CI credential. Alerts dedup by policy/env/window, cooldown, acknowledge, signed webhook, no raw PII. UI distinguishes online observational vs offline curated datasets, not directly comparable without matching population.

## Telemetry operational metrics
ingest lag, queue depth, eval duration, failed judge calls, cost budget remaining, duplicate event count, export errors, dropped spans. Internal OpenTelemetry instrumentation excludes secrets/payload by default. Runbook for provider outage, quota exhaustion, failed apply, data leak and replay.


## Integração com runtime de aplicação
O runtime geral de 14 emite spans para ingestão, retrieval, model calls, tool calls, guardrails e workflow steps. Avaliações offline executam a mesma revision em ambiente isolado, com dataset/versionamento, replay autorizado e ferramentas de escrita substituídas por sandbox. Online recebe eventos assíncronos sem bloquear resposta. Métricas de tool selection, argumentos, task success e trajectory devem declarar ground truth/rubric; não usar sucesso HTTP como sucesso de negócio. Compiler gera runtime manifest e configs de ingestão, index, agente, MCP, tracing e avaliação a partir da mesma IR.
