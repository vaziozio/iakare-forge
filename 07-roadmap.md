# 07 — Roadmap v2
Escopo completo não significa implementar todo o catálogo. Priorizar uma fatia vertical real antes de novos adapters. Estimativas anteriores de 24–38 dias não se aplicam ao escopo ampliado; estimar novamente após spikes de MCP, RAG e runtime. Sem compromisso de prazo.

| Marco | Entrega | Aceite mínimo |
|---|---|---|
| M0 | monorepo, compose, CI, IR v2, registry e ADRs | clone limpo; schema, hash e testes determinísticos |
| M1 | canvas infinito, subgrafos, inspector, import/export, revisions | round-trip sem perda; portas inválidas rejeitadas; layout não altera hash |
| M2 | runtime, gateway Gemini/OpenAI/Claude/custom, RAG PDF/texto + Qdrant | ingestão real, consulta com citações, ACL testada, troca de modelo |
| M3 | MCP HTTP, agente limitado, sessão, guardrails, wizard e harness | descoberta real, read tool, bloqueio de write, recomendação editável, orçamento e timeout |
| M4 | OTLP, Langfuse, online/offline, CI gate, compiler/deploy local | execução end-to-end de 18, trace correlacionado, regressão bloqueada |
| M5 | Datadog export, hardening, benchmark, docs e release | demo reproduzível, matriz de suporte e limitações, security tests |
| M6 | cloud IAM, OpenTofu, hybrid search/rerank, adapters adicionais | pilotos e testes de integração por capability; approvals e drift |
| M7 | multi-agent avançado, marketplace, otimização | plugins revisados, benchmark e governança |

## Backlog e gates
M0: schemas, OpenAPI, migrations, core pure, mock fixtures rotuladas, Docker health, lockfiles. M1: forms gerados de schema, history, diff e conflitos, nested graph, palette. M2: request context, model adapter contract, index version, document lifecycle, retrieval, citation IDs, CLI invoke. M3: MCP SDK, auth, capabilities, allowlist, approvals, bounded agent loop, wizard structured output + deterministic validation. M4: isolated workers, sample/dedup, dataset version, score provenance, signed gate, deterministic plan hash, approved local apply/verify. M5: tenant isolation, load tests, docs in English, demo video, support matrix and changelog. Cada marco exige lint/typecheck/test/build, sem secrets, evidências e ADRs. Não avançar com falha crítica.

## CLI desejada
`evalmesh validate stack.yaml`, `evalmesh plan stack.yaml`, `evalmesh apply --plan-id ID`, `evalmesh verify --operation-id ID`, `evalmesh ingest --kb ID --file FILE`, `evalmesh invoke --app ID`, `evalmesh eval --dataset golden.jsonl --stack stack.yaml`, `evalmesh gate --run-id ID --format junit`. Segredos via store/env/stdin, nunca args. Apply exige aprovação vinculada ao plano. A demo de 18 é o critério de saída M4. Publicar releases alpha após M3, beta após M5, apenas se testes reais passarem.
