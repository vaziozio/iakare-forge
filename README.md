# Iakare Forge — AI Engineering Studio (v2)

> Product name: **Iakare Forge**. Technical identifiers keep the original `evalmesh` prefix for compatibility:
> Python packages `evalmesh_core` / `evalmesh_api`, CLI `evalmesh`, env vars `EVALMESH_*`, IR `apiVersion: evalmesh.io/v2alpha1`.

Nome provisório. Especificação para implementação de um produto open source, self-hosted, que transforma requisitos de uma aplicação de IA em uma arquitetura editável, validada e executável de aplicações, RAG, agentes, MCP, infraestrutura, observabilidade, avaliações e operação. O objetivo é integrar ferramentas existentes, não reimplementar cada backend nem prometer produção pronta sem evidências.

## Como usar com o agente de código
1. Entregue esta pasta integralmente ao agente. Peça para ler `AGENTS.md` primeiro e todos os documentos numerados antes de escrever código.
2. Implemente a fatia vertical M0–M4 definida em `07-roadmap.md`; não implemente todo o catálogo de uma vez.
3. Use `examples/` como contrato inicial e fixture de testes; nenhum exemplo contém credencial real.
4. Execute os quality gates, entregue uma demonstração reproduzível e registre decisões em ADRs.

## Índice
- 01-product.md — visão, escopo, jornadas e posicionamento.
- 02-ux.md — canvas infinito, wizard e experiência de operação.
- 03-architecture.md — arquitetura, IR, APIs, persistência e estados.
- 04-registry-integrations.md — conectores, provedores e extensibilidade.
- 05-harness.md — recomendação, validação e estimativas verificáveis.
- 06-runtime-evaluation.md — provisionamento, telemetria, métricas e execução.
- 07-roadmap.md — fases, backlog, critérios de aceite e demo.
- 08-security-testing.md — segurança, testes, operações e qualidade.
- 09-market.md — diferenciação e hipóteses a validar.
- examples/ — arquitetura YAML e contrato de componente JSON.

- 10-mcp-toolkit.md — MCP e ferramentas.
- 11-rag-engine.md — ingestão e retrieval.
- 12-agent-runtime.md — agentes, workflows e memória.
- 13-component-composition.md — subgrafos, templates e IR v2.
- 14-ai-runtime.md — runtime executável e deploy.
- 15-marketplace.md — extensão e distribuição.
- 16-architecture-optimizer.md — recomendações e otimização.
- 17-capability-catalog.md — catálogo e maturidade.
- 18-acceptance-demo.md — cenário integrado e matriz de aceite.

## Decisões assumidas
React/TypeScript + React Flow, Python/FastAPI, PostgreSQL, Redis/worker, Docker Compose; OpenTelemetry e LiteLLM como mecanismos reutilizáveis quando compatíveis. Gemini é default configurável do wizard, não dependência: OpenAI, Anthropic Claude, cloud e endpoints privados são alternativas. MVP não provisiona infraestrutura cloud arbitrária; primeiro conecta instalações existentes e sobe uma stack local controlada. Licença sugerida Apache-2.0 para código próprio, sujeita à verificação das dependências. Nenhuma integração foi implementada ou testada neste pacote; nomes de modelos e capacidades devem ser descobertos/confirmados nas APIs e documentação vigentes.
