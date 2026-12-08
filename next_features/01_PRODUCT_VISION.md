# 01 — Product vision and positioning

## 1. Tese

**Forge is an AI engineering control plane — not another workflow builder.**

A unidade de trabalho não é apenas o workflow. É o sistema de IA: arquitetura, recursos, interfaces, dependências, políticas, evidências e ciclo de vida. O canvas existente continua útil e permanece exatamente como está; o novo workspace acrescenta perspectivas especializadas para compreender e operar a engenharia desse sistema.

A inspiração é a experiência de ferramentas de infraestrutura declarativa e plataformas internas de engenharia (Terraform, Pulumi, CUE e Backstage), e não uma promessa de compatibilidade ou equivalência funcional a essas ferramentas. A visão busca combinar a acessibilidade visual com o controle esperado por engenharia, segurança e plataforma. O Forge pode coexistir com n8n, Dify, Flowise, LangGraph, PydanticAI, SDKs diretos e outros runtimes, desde que os conectores reais suportem a integração. Não requer substituir nenhuma dessas ferramentas.

## 2. Modelo mental

| Perspectiva | Pergunta do usuário | Interface |
|---|---|---|
| Compose | Do que meu sistema é feito? | Overview, Architecture, Catalog, Canvas existente |
| Run | Como ele é executado e implantado? | Runtime, Deployments |
| Assure | Como sei que é seguro e confiável? | Contracts, Policies, Validation, Evaluation, Observability |
| Evolve | Como comparo versões e opero com eficiência? | FinOps, Change Review, History |

Esses grupos organizam a navegação e a narrativa, não implicam que novos serviços ou engines sejam criados nesta entrega.

## 3. Personas e jobs-to-be-done

- AI engineer: visualizar recursos, contratos, dependências e métricas sem perder o acesso ao canvas original.
- Platform engineer: identificar provedores, ambientes, limites de responsabilidade e estado de integração; revisar a arquitetura declarada.
- Security engineer: visualizar superfícies de egress, permissões, políticas e evidências, distinguindo configuração de enforcement real.
- Tech lead: revisar mudanças, identificar riscos, apresentar maturidade e decidir próximos passos com evidências.

## 4. Escopo rigoroso

### Nesta evolução

- Workspace de engenharia adicional e navegação agrupada.
- Novas telas com leitura de dados existentes por adaptadores não invasivos, estados de integração e documentação contextual.
- Wireframes, estados de carregamento/erro/vazio, acessibilidade, testes e consistência visual.
- Deep links para o canvas e outras interfaces existentes, sem modificar sua lógica ou aparência.
- Visualização declarativa de arquitetura, contratos e regras apenas quando houver fonte confiável; exemplos didáticos isolados e identificados.
- Revisão da comunicação nas novas telas. README público pode receber proposta de texto separada; edição do README atual só com autorização.

### Fora de escopo

- Refatorar ou substituir canvas, nós, editor, runtime, APIs, banco, autenticação, integração, deploy, estado ou fluxo existente.
- Criar novas engines de policy, deployment, evaluation, advisor, runtime ou infraestrutura como requisito desta entrega.
- Introduzir DSL canônica nova, reestruturar persistência ou tornar o workspace obrigatório.
- Automatizar alterações em infraestrutura, credenciais, configurações ou políticas.
- Prometer que visualizar uma política equivale a enforce, que exibir YAML equivale a Infrastructure as Code, ou que checks de UI constituem auditoria de segurança.

## 5. Diferenciação demonstrável

A experiência deve destacar explicitamente:

1. System-first: uma visão unificada das responsabilidades e recursos, não uma sequência de triggers.
2. Declarative-first: apresentar o estado declarado que já existir em fonte real e a proveniência do documento. Onde não existir, apresentar como conceito de evolução.
3. Evidence-first: toda métrica, status ou regra vem de evidência rastreável, com timestamp e fonte.
4. Engineering-first: contratos, revisão, versionamento e limites de segurança são perspectivas de primeira classe.
5. Provider-agnostic by design: mostrar as integrações reais sem impor um provedor. OpenAI, Anthropic, Gemini, Langfuse, OpenTelemetry, Datadog, RAG, MCP e BYOI são exemplos de ecossistema, não integrações automaticamente garantidas.

## 6. Critérios de sucesso da experiência

- Em 30 segundos, uma pessoa entende que o Forge trata sistemas de IA como ativos de engenharia.
- Em até três ações, consegue localizar a arquitetura e abrir o canvas atual.
- Consegue distinguir dados reais, derivados, indisponíveis e exemplos.
- Um engenheiro identifica quais contratos, riscos e integrações podem ser verificados de fato.
- Nenhum comportamento do produto atual muda por consequência do novo workspace.

## 7. Declaração de visão

> Don't just automate workflows. Engineer AI systems.
>
> Forge brings an engineering perspective to AI systems: architecture, contracts, policies, evaluation and operational evidence, while preserving the flexibility of your existing stack.

Ajustar verbos de marketing à implementação: `supports` somente com evidência; `designed for` ou `planned` para roadmap.
