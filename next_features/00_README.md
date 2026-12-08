# IAkare Forge — Engineering Experience Expansion

**Objetivo:** enriquecer a experiência do Forge com novas telas de arquitetura, contratos, validação e operação, posicionando-o como AI Engineering Control Plane. A implementação existente permanece intacta.

**Estratégia:** expansão aditiva de UI. Não é uma reescrita de plataforma, novo runtime, engine de execução ou migração arquitetural. As telas são interfaces de engenharia sobre capacidades existentes; funcionalidades ainda não suportadas serão explicitamente identificadas como planejadas, sem simular sucesso.

## Como utilizar

1. Copie esta pasta para `docs/forge-experience/` do repositório (ou entregue o ZIP ao agente de código).
2. Envie ao agente o conteúdo de `06_AGENT_PROMPT.md`.
3. Exija a auditoria read-only e o mapa de integração antes da implementação.
4. Implemente por fatias pequenas e valide cada uma com os testes de não regressão.
5. Ative a nova experiência por feature flag ou rota isolada, se o projeto permitir; não altere a rota inicial atual por padrão.

## Índice

| Arquivo | Propósito |
|---|---|
| `01_PRODUCT_VISION.md` | Filosofia, posicionamento, escopo e comunicação |
| `02_UX_SCREEN_SPEC.md` | IA, wireframes textuais, telas e critérios de interação |
| `03_INTEGRATION_AND_SAFETY.md` | Preservação da base, adaptadores read-only, estados e segurança |
| `04_ROADMAP_AND_ACCEPTANCE.md` | Sequência de implementação e critérios de aceite/testes |
| `05_PRODUCT_COPY_AND_DEMO.md` | Textos em inglês, narrativa e roteiro de demonstração |
| `06_AGENT_PROMPT.md` | Instrução executável para Codex/Claude Code |

## Decisões e limitações

- A proposta inicial é um novo workspace opcional de engenharia com navegação própria. Não substitui a experiência atual sem aprovação explícita.
- Rótulos em inglês e design system existente como default; não introduzir identidade visual conflitante.
- Os exemplos de manifestos, políticas e resultados são conceituais, não contratos comprovadamente implementados no Forge.
- O repositório público não pôde ser consultado nesta sessão. Nenhum nome de arquivo, framework ou endpoint interno é presumido. O agente deve mapear a base local real.
- A lacuna de mercado entre low-code e código puro é uma hipótese de posicionamento. Não afirmar que concorrentes não têm tipagem, revisão, testes ou governança sem evidência atual.
- Nenhuma tela nova justifica alterar os módulos existentes. Se a integração exigir mudanças neles, parar essa integração e registrar o bloqueio; entregar estado honesto e solicitar aprovação separada.
