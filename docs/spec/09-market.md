# 09 — Mercado, posicionamento e validação

## Contexto
Pesquisa qualitativa anterior nesta conversa identificou LangWatch, Langfuse, OpenLIT, Opik, Maxim, Haystack, LiteLLM, Massdriver e ferramentas de arquitetura cloud como alternativas próximas. Não houve teste prático nem confirmação de exclusividade; documentação e preços mudam. Antes de comercializar, verificar versões, capacidades, licenças, APIs e termos de uso oficiais.

| Alternativa | Sobreposição a investigar | Link oficial |
|---|---|---|
| LangWatch | workflows, avaliação, observabilidade e governança | https://langwatch.ai/ |
| Langfuse | traces, datasets, avaliações, experimentação | https://langfuse.com/ |
| OpenLIT | OpenTelemetry, avaliação, integração | https://github.com/openlit/openlit |
| Opik | avaliação e observabilidade | https://github.com/comet-ml/opik |
| Maxim | avaliação no-code e simulação | https://www.getmaxim.ai/ |
| Haystack | composição visual e operação de AI pipelines | https://www.deepset.ai/ |
| LiteLLM | gateway e interoperabilidade de modelos | https://docs.litellm.ai/ |
| Massdriver | composição e provisionamento de infra | https://massdriver.io/ |
| Langflow | canvas de componentes AI | https://www.langflow.org/ |

## Diferencial a provar
Wizard orientado a requisitos operacionais (não apenas prompts), canvas editável que compila para IR portável, harness com evidência e estimativas, BYOK/BYOB, conectores para stacks existentes, avaliação online/offline e aprovação de mudanças. A diferença deve ser mensurável: tempo e esforço para conectar e operar uma stack, cobertura de políticas e portabilidade. Não afirmar ser primeiro/único.

## Validação rápida
Entrevistar 5–10 AI engineers/tech leads com app existente; perguntar como conectam telemetria, quem define métricas, custo de manutenção, exemplos de regressão, obstáculos de segurança, quem aprova compra. Demonstrar M4; pedir que configurem sua própria stack sem ajuda; cronometrar e registrar bloqueios. Comparar mesmo cenário manual em Langfuse/LangWatch versus EvalMesh (tempo, passos, falhas, manutenção). Hipótese de sucesso: 3 pilotos independentes e redução de pelo menos 50% no esforço de setup medido; hipótese, não resultado. Priorizar conectores pelos pedidos reais.

## Estratégia open source
Core self-hosted gratuito, documentação e SDK; futuro cloud gerenciado, suporte, integrações e governança. Não bloquear portabilidade para monetizar. Verificar licenças de dependências e marcas; nome EvalMesh provisório. Para portfólio: README em inglês, demo real, benchmark reproduzível, ADRs, issues de integração, contribuições upstream quando pertinente. Para IAkare: piloto pago somente após medir valor; posicionar VALUE first, não AI first.


## Escopo ampliado: concorrência e hipótese
Langflow, Dify, Haystack e outros builders visuais passam a ser concorrentes diretos; LangWatch/Langfuse são alternativas e potenciais integrações; Massdriver é referência de infraestrutura visual. Não presumir exclusividade. Benchmark proposto: mesma aplicação RAG + MCP + avaliação + deploy em cada produto; medir tempo de setup, editabilidade, portabilidade, controles de tool access, qualidade do retrieval e manutenção. Diferencial a provar: wizard de arquitetura baseado em requisitos e catálogo, harness com evidências, runtime portável e interoperabilidade. Esta revisão não inclui novo teste prático de concorrentes.
