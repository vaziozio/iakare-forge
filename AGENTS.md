# Instruções para o agente de código

Você é responsável por construir um produto utilizável, não um mockup. Leia `docs/spec/README.md`, `docs/spec/01`–`18` e exemplos. Antes de implementar, registre plano de tarefas, versões verificadas das dependências, riscos e ADRs. Se houver repositório existente, inspecione-o e preserve código útil. Não faça alterações destrutivas nem publique nada sem autorização.

## Regras não negociáveis
- Architecture IR versionada é a fonte de verdade; canvas, wizard, YAML e compiler operam sobre a mesma estrutura.
- LLM sugere somente JSON estruturado; nunca executa comandos, escolhe secrets, inventa plugins ou concede permissões.
- Separe design, validate, plan, apply, verify, operate. Apply exige aprovação explícita vinculada ao hash do plano; nenhuma operação cloud implícita.
- Não apresente mock como real. Use fixtures sinalizadas; status de integração depende de probe real. Não invente métricas, preços, quotas ou resultados de carga.
- Não grave keys em frontend, logs, YAML, commits, snapshots, exports ou prompts. Use referências de secrets. Nunca envie documentos privados ao wizard sem consentimento explícito.
- Utilize interfaces tipadas, migrations, testes, timeout/retry limitado, idempotência e isolamento por projeto. Use UTC internamente.
- Dependências externas devem ter versão fixada, licença compatível e documentação oficial verificada. Não implemente adapters fictícios para preencher catálogo.
- Caso de uso é cliente da plataforma: fica em pasta própria fora deste repositório e fala com o Forge só por API, CLI e MCP. Quem trabalha num caso não altera a plataforma; o que faltar vira pedido escrito na pasta do caso, tratado aqui como mudança normal (backlog, testes, documentação). Exceção: os exemplos mantidos em `examples/`.
- UI em inglês por padrão, preparada para i18n; documentação de desenvolvimento em inglês, mantendo estas especificações PT-BR.

## Sequência inicial
1. Scaffold monorepo, CI, compose, health checks e dados de demonstração.
2. Defina IR, registry, validação estrutural, endpoints e persistência; teste antes do canvas.
3. Construa canvas editável com import/export YAML, undo/redo e painel de diagnóstico.
4. Implemente runtime, RAG e conectores reais, depois MCP, agente e wizard com Gemini + opção de OpenAI/Anthropic/custom endpoint, conforme roadmap v2.
5. Feche a fatia vertical: documentos → indexação → retrieval → agente com MCP → modelo → resposta com citações → trace → avaliação online/offline → gate CI. Siga a ordem revisada do roadmap. Nunca trate a aplicação demo como mera fonte de traces.
6. Ao final de cada milestone execute lint, typecheck, testes, build, scan de secrets e smoke test. Documente resultados reais e pendências.

## Definition of Done por PR
Código + testes + documentação + logs úteis sem payload sensível + migration reversível quando aplicável. PR pequeno, com critérios de aceite ligados ao roadmap. Nunca faça commits artificiais para movimentar contribuição. Se uma API não suportar uma operação, marque capability unsupported e ofereça alternativa explícita.
