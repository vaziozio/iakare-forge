# 02 — UX / screen specification

## 1. Navegação proposta

Uma nova rota de workspace (nome sugerido `/engineering`, sujeito ao roteamento existente) com layout próprio, selecionável sem substituir a home atual. Os caminhos abaixo são nomes conceituais, não endpoints existentes. Usar o design system, temas, tokens, componentes e ícones já adotados pelo Forge; sem estilos globais que alterem a aplicação anterior.

```text
ENGINEERING WORKSPACE
  COMPOSE
    System overview
    Architecture
    Resource catalog
    Open canvas ↗            [rota existente]
  RUN
    Runtime & environments
    Deployments
  ASSURE
    Contracts
    Policies & security
    Validation
    Evaluation
    Observability
  EVOLVE
    Cost & efficiency
    Change review & history
```

Header: breadcrumb, contexto do sistema/projeto, ambiente (se houver), indicador de origem/freshness e botão `Open existing canvas`. Se não houver suporte ao conceito de sistema, mapear o contexto existente e nomeá-lo fielmente. Não criar registros apenas para preencher a seleção.

### Padrão universal

- Título com frase de propósito; seção principal com dados; painel `Evidence & source` com origem e horário.
- `Connected`, `Derived`, `Not connected`, `Unavailable`, `Example only` são estados distintos. `Unknown` não é `Healthy`, `Not evaluated` não é `Pass`.
- Estados loading/skeleton, vazio com ação de navegação válida, falha com retry somente da consulta, permissão negada e dados parciais.
- Um badge de ambiente/versão só aparece quando houver dado real. Evitar KPIs decorativos ou valores zero para representar ausência de dados.
- Tabelas com busca e filtros locais quando úteis; navegação por teclado, foco visível e contraste AA. Não depender apenas de cor para indicar risco.
- Em telas pequenas, sidebar recolhível e cards empilhados; canvas original não sofre qualquer mudança responsiva.
- CTAs somente operacionais quando houver ação existente e suportada. Nenhum botão de deploy, approve, enforce ou re-run fictício.

## 2. P0 — System Overview

**Objetivo:** deixar clara a natureza de sistema, e não workflow.

```text
[System name]           [Environment] [Open canvas ↗]
Architecture / Assurance / Operations
[Resources] [Contracts] [Checks] [Operational signals]
System topology summary         Engineering readiness
Resource groups                 Evidence coverage
Recent real changes             Integration status
```

Cards: componentes inventariados, cobertura de evidências, resultados de validação e sinais operacionais — apenas contagens e métricas reais. A ausência de dado aparece como `Not available`. Não construir score de maturidade artificial; preferir checklist de evidências observáveis.

Interações: clicar em recurso abre detalhes; contrato abre Contracts; check abre Validation; sinal abre Observability. `Open canvas` retorna à interface original preservando contexto suportado. Se não existir ID persistente de sistema, exibir contexto atual sem inventar novo modelo.

Aceite: a tela não faz writes; cada KPI tem denominador/fonte quando aplicável; valores não disponíveis são explícitos.

## 3. P0 — Architecture

**Objetivo:** dar uma leitura estrutural da solução, sem criar outro editor visual de workflows.

```text
Architecture       [Topology | Declared configuration]
[Model providers] [Agents] [Retrieval] [Tools] [External services]
              Read-only dependency topology
[Resource detail: type, connections, config metadata, source]
[Declared config / copy / download if existing safe representation]
```

- Agrupar recursos por capacidades: interfaces, runtime/agents, models, RAG/storage, tools/MCP, integrations e assurance. Tipos desconhecidos ficam em `Other`; não deduzir categoria por nome sem marcar inferência.
- Preferir lista ou diagrama read-only com relações que existam explicitamente; não fabricar setas. Sem drag/drop, sem salvar, sem editar o canvas.
- Mostrar configuração declarada a partir de representação nativa existente. Se houver apenas configuração de nós, rotular `Read-only projection of existing configuration`; não declarar que é um manifesto de infraestrutura canônico.
- Configuração exportável somente se redigida para excluir segredos, prompts/dados sensíveis e informações fora de permissão. Se a projeção segura não for possível, não oferecer exportação.
- Link `Edit in existing canvas` navega para a interface atual, sem alterar sua lógica.

Aceite: topologia e configuração têm proveniência; graph read-only não executa ações; nenhuma edição sincronizada nova.

## 4. P0 — Resource Catalog

**Objetivo:** experiência tipo catálogo de plataforma, que mostra componentes como ativos.

```text
Resource catalog     [Search] [Type] [Connection status]
Name | Type | Provider | Context | Source | Status
[Detail drawer: identity, supported capabilities, dependencies, links]
```

Inventariar somente o que já existir no Forge: provedores, servidores, ferramentas, modelos, armazenamento, serviços e demais componentes. Separar `Configured` de `Reachable` e `Operational` (cada um depende de evidência própria). Não realizar health check externo automaticamente. Nunca exibir API keys, headers de autenticação ou env vars sensíveis. Conexões sugeridas podem ser uma seção separada de roadmap, não misturadas aos recursos reais.

Aceite: filtros operam nos dados autorizados; clicar em configuração abre o fluxo existente quando disponível; não provisiona recurso.

## 5. P0 — Contracts

**Objetivo:** tornar interfaces de engenharia visíveis.

```text
Contracts    [Inputs / Outputs / Tool interfaces]
Resource | Interface | Schema availability | Version | Evidence
[Schema viewer] [Example payload, if safe] [Source]
```

- Mostrar contratos que realmente existam: JSON Schema, modelos tipados, schemas de ferramentas, outputs estruturados ou outros contratos nativos.
- Se a base só tiver metadados de campos, rotular `Observed interface metadata`, não contrato validado. Não inferir tipos obrigatórios sem base.
- Exibir required, tipos, constraints, versão e exemplos apenas quando presentes e permitidos. Não mostrar prompts ou outputs reais por padrão.
- `No declared contract found` é um estado útil e não acusa falha de segurança.
- Exemplo didático isolado pode ensinar como um contrato declarativo seria representado no futuro.

Aceite: contrato observado ≠ schema formal ≠ runtime validation. Não gerar nova tipagem no runtime nem registrar contrato automaticamente.

## 6. P0 — Policies & Security

**Objetivo:** dar visibilidade ao limite entre arquitetura declarada e enforcement.

```text
Policies & security        [Declared | Evidence]
Policy | Scope | Source | Enforcement evidence | Last checked
External destinations / egress inventory
Trust boundaries and permission metadata
Unverified areas / integration gaps
```

Categorias: egress/destinos, acesso, limites de execução, dados sensíveis, segredos, ferramentas privilegiadas, modelos permitidos, aprovação humana. Exibir apenas configuração/evidências reais; a ausência vira `Not assessed`. URLs devem ser redigidas (sem credenciais, query sensível). Não interpretar uma conexão cadastrada como allowlist efetivamente aplicada. Não fazer chamadas externas ou red teaming automaticamente.

Aceite: diferenciar `Declared`, `Observed enforcement`, `Not verified`; nenhum status `Secure` genérico; nenhuma mudança de policy nesta entrega.

## 7. P0 — Validation

**Objetivo:** aproximar o Forge da experiência mental de `validate`/`plan`, sem inventar uma engine.

```text
Validation                [Latest available report]
Check | Scope | Result | Severity (if known) | Evidence
Contract checks / Reference checks / Policy checks / Regression evidence
[Detail: rule, source, observed result, timestamp]
```

Exibir checks existentes ou relatórios reais que a base forneça. A UI pode identificar informações ausentes como `Coverage gaps`, mas não convertê-las em violações formais. Nenhuma validação estática de segurança deve ser apresentada como executada sem evidência. `Run validation` só se houver operação atual explicitamente autorizada; caso contrário omitir ação. Não adicionar engine de checks nesta fase.

Aceite: resultados ausentes são `Not run` / `Unknown`; checks têm origem; não expõe conteúdo sensível de traces ou erros.

## 8. P1 — Runtime & Environments

Inventário read-only de executores, versões, ambiente e configurações permitidas, somente se existentes. Mostrar histórico ou estados atuais de runs quando registrados. `Open run` remete à interface existente. Distinguir configuração de execução observada; sem novo scheduler, sem alterar executor, sem start/stop fictícios.

## 9. P1 — Deployments

Exibir ambientes, deployment records, versões e evidências disponíveis. Mostrar status `Not connected` quando não houver fonte. Não implementar deploy ou integração com Terraform/Pulumi/Kubernetes nesta evolução. Links de deployment somente para destinos conhecidos e autorizados. Não apresentar um workflow salvo como deployment de infraestrutura.

## 10. P1 — Evaluation

Visão de datasets, golden sets, suites, runs e métricas se a implementação disponibilizá-los. Para sistemas estocásticos, exibir tamanho amostral, repetições, agregação e intervalo de confiança quando realmente calculados pela fonte. Separar task success, groundedness, retrieval metrics e contract pass rate. Não inventar runs, resultados ou confiança estatística. Se não houver integração, mostrar a capacidade planejada e como ela se encaixa no ciclo de engenharia.

## 11. P1 — Observability

Mostrar métricas existentes de latência, falhas, traces, tokens e custo. Cada indicador contém intervalo de tempo, unidade e fonte. Links para traces existentes autorizados, sem copiar payloads brutos. Traces por etapa/agente quando disponíveis. Sem criar collector, instrumentar runtime ou adicionar SDK nesta entrega. Sem polling desnecessário; respeitar comportamento da API atual.

## 12. P1 — Cost & Efficiency

Tabela de custo por recurso/provedor, volume e latência somente com telemetria real. Indicar moeda, período, método (observado ou estimado) e cobertura. Se custo calculado localmente não tiver tabela de preço conhecida e datada, não calcular. Não estimar economia fictícia. Não efetuar ações automáticas de otimização ou troca de modelo.

## 13. P1 — Change Review & History

Visualização de histórico real e diffs de versões quando disponíveis. Exibir mudanças de arquitetura, configuração, política e contratos somente se snapshots existentes e seguros permitirem. Comparação textual ou estrutural read-only; sem Git writes, PR automáticos ou nova persistência. Sem status `Approved` sem registro de aprovação real. Se não houver histórico, não criar versões retroativas: mostrar `Version history not available`.

## 14. Tela transversal — integração indisponível

Padrão de empty state:

> No evaluation records are available for this system yet.
> This workspace displays evidence from your connected engineering tools. Evaluation runs are not configured in the current system.

Ações: `Open existing canvas` e, quando houver documentação local confiável, `View integration details`. Um botão `View example` pode abrir uma demonstração claramente marcada `Example — not your system`; não misturar fixtures com dados de produção.

## 15. Ordem de entrega visual

Primeiro Overview + Architecture + Catalog; depois Contracts + Policies + Validation; depois Runtime/Deployments/Evaluation/Observability/FinOps/History conforme disponibilidade. A profundidade de cada tela depende da base existente; telas vazias devem ser úteis e honestas, e não um painel cheio de promessas.
