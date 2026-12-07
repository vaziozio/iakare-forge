# 01 — Produto

## Problema e proposta
Uma equipe que constrói ou opera RAG, agentes ou aplicações LLM precisa compor modelos, ferramentas MCP, ingestão, retrieval, memória, runtime, tracing, métricas, datasets, avaliação, segurança, custos e infraestrutura. As ferramentas existem, mas a composição, compatibilidade e operação consomem engenharia. EvalMesh oferece uma camada de design, recomendação, validação e operação sobre ferramentas escolhidas pelo usuário.

Pitch: Design, validate and operate your AI stack. Bring your own models, tools and infrastructure.

## Personas e jobs
- AI engineer: conectar uma app existente e obter avaliação reproduzível em minutos, sem reescrever instrumentação.
- Tech lead: escolher componentes com trade-offs explícitos, aprovar mudanças, padronizar qualidade e segurança.
- Plataforma/SRE: aplicar políticas, monitorar custo e confiabilidade, exportar configuração, evitar lock-in.
- Consultoria: criar templates reutilizáveis por cliente, sem misturar credenciais ou dados.

## Dois modos equivalentes
A. Blank canvas: arrastar componentes, configurar, ligar portas tipadas, validar e executar.
B. Wizard: informar caso de uso, maturidade, volume, requisitos, arquivos e serviços existentes; receber até três propostas (econômica, equilibrada, robusta), com premissas e riscos; selecionar uma e abrir no mesmo canvas. Alterações posteriores são manuais ou assistidas por diff, sempre revisáveis.

## Escopo de produto
MVP: dois modos, construir aplicação greenfield ou conectar aplicação existente. Entregar RAG funcional com ingestão PDF/texto, chunking, embeddings, Qdrant, retrieval e citações; agente limitado com MCP real; gateway multi-modelo; tracing, avaliação online/offline, dashboard, gate CI e deploy local. Usar credenciais próprias. Componentes avançados ficam no catálogo como planned, não como funcionalidades prontas.
V1: múltiplos projetos, mais conectores, política corporativa, alertas, deploy cloud com OpenTofu e executor isolado, detecção de drift de configuração.
Futuro: ingestão multimodal/OCR avançada, Graph RAG, múltiplos agentes, marketplace assinado, cloud gerenciada, otimização assistida e recomendações baseadas em benchmarks reais.

## Requisitos de valor
- Primeira avaliação real em até 15 min como meta de usabilidade (medir, não prometer).
- Trocar provedor de judge sem alterar regra de negócio, preservando diferenças de score e calibração.
- Exportar arquitetura reimportável, sem secrets, e executar gate de CI sem depender da UI.
- Mostrar quais ferramentas são apenas conectadas, provisionadas, simuladas ou indisponíveis.
- Cada recomendação deve explicar por que foi escolhida, alternativas descartadas e o que ainda exige teste.

## Métricas de produto
Tempo mediano até primeiro trace/score; % de setups bem-sucedidos; % de recomendações aceitas/editadas; erros por adapter; custo de avaliação; usuários que retornam; número de stacks reproduzíveis; tempo de engenharia poupado medido em piloto. Não usar estrelas GitHub como única validação comercial.

## Fora do escopo inicial
Treinar modelos, substituir Datadog/Langfuse, vender capacidade GPU, provisionar qualquer recurso via prompt, executar código arbitrário de terceiros, garantir SLA a partir de estimativa. Sem faturamento SaaS antes de validar uso real.
