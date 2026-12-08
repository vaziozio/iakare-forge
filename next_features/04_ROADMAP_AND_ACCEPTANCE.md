# 04 — Implementation roadmap and acceptance criteria

## Fase 0 — Audit & freeze baseline

Entregar inventário, mapa de integração, lista de rotas existentes, estado de testes, escopo de arquivos e riscos. Definir quais telas têm dados reais, derivados, nenhum dado ou permissão insuficiente. Nenhuma edição da base. Se não existir extension point, preparar wiring proposto separado; não realizar sem aprovação.

**Gate:** a fronteira de preservação está documentada e cada fonte candidata é verificada ou identificada como indisponível. Sem descoberta confiável, manter UI isolada.

## Fase 1 — Workspace shell + Compose (P0)

- ENG-01: shell opcional, navegação, contexto, estados, componentes locais e acessibilidade.
- ENG-02: Overview com links reais e evidências.
- ENG-03: Architecture, topologia read-only e configuração nativa/projeção redigida.
- ENG-04: Resource Catalog com filtros e detalhes.

**Gate:** nenhuma alteração visual no canvas, nenhuma gravação, nenhuma métrica fabricada, navegação válida para telas disponíveis. Layout responsivo e loading/error/empty testados. Se wiring não autorizado, módulo isolado apresentado via mecanismo de desenvolvimento já existente (se houver) ou testes, com limitação registrada.

## Fase 2 — Assurance (P0)

- ENG-05: Contracts e visualização de schema, com distinção entre declaração/observação.
- ENG-06: Policies & Security com egress inventory apenas quando fonte existente fornecer metadados seguros.
- ENG-07: Validation com relatórios/checks existentes e cobertura de evidência.

**Gate:** `Not evaluated` nunca aparece como `Pass`; nenhum segredo exposto; nenhuma chamada externa causada por render; nenhum novo mecanismo de segurança anunciado como funcional. Conferir exemplos de faltas de evidência.

## Fase 3 — Operations & Evolution (P1)

- ENG-08: Runtime & Environments; ENG-09: Deployments.
- ENG-10: Evaluation; ENG-11: Observability.
- ENG-12: Cost & Efficiency; ENG-13: Change Review & History.

Priorizar telas com dados reais; as demais podem ser entregues com estados de integração honestos. Não expandir backend para alimentar KPIs. Se uma tela só tiver conteúdo conceitual, agrupá-la como `Planned capabilities` ou manter fora da navegação principal para não diluir a experiência.

**Gate:** períodos/unidades/fontes coerentes; distinção entre custo estimado e observado; nenhum deploy, re-run ou approval fictício; nenhum histórico inventado.

## Fase 4 — Polish, demo & release readiness

- ENG-14: refinamento visual usando tokens existentes, acessibilidade e responsividade.
- ENG-15: testes de regressão, evidência de diffs, estado dos testes e relatório de entrega.
- ENG-16: roteiro de demo, screenshots reais quando possível e proposta de comunicação separada.
- ENG-17: revisar diff mínimo de integração para aprovação, se necessário. Não publicar nem fazer push automaticamente.

## Matriz de testes

| ID | Cenário | Resultado esperado |
|---|---|---|
| T01 | Abrir aplicação pela rota padrão | Experiência original idêntica |
| T02 | Abrir canvas e repetir fluxo baseline | Mesmos resultados/efeitos e rotas, em ambiente seguro |
| T03 | Abrir workspace | Shell novo isolado; sem mutação no domínio |
| T04 | Fonte indisponível ou resposta parcial | Estado explícito; sem zero/verde fabricado |
| T05 | Recurso com campos desconhecidos | UI robusta, sem inventar categoria/contrato |
| T06 | Selecionar contexto sem permissão | Estado de acesso negado; sem vazamento |
| T07 | Dados contendo token/PII em campo inesperado | Adapter não encaminha campo; export não inclui segredo |
| T08 | Política declarada sem enforcement | Estado `Not verified`, não `Enforced` |
| T09 | Validação sem runs | `Not run`/`Unavailable`; não `Pass` |
| T10 | Tela de example | Aviso permanente; dados segregados; nenhum efeito |
| T11 | Deep link para canvas | Rota existente; contexto somente se suportado |
| T12 | Render das telas | Nenhum POST/PATCH/DELETE, deploy, provider call ou execução inesperada |
| T13 | Navegação teclado/mobile | Foco, contraste, layout legível; canvas inalterado |
| T14 | CI/testes e diff | Baseline preservado; testes originais intactos |
| T15 | Custo sem fonte válida | Indisponível; não estimar indevidamente |
| T16 | Dados de outro tenant/projeto | Bloqueados conforme autorização existente |
| T17 | Schema/config contendo markup | Exibido escapado; sem execução |

Mocks e testes devem respeitar ferramentas já presentes. Não adicionar dependências apenas para alcançar cobertura. Se algum teste não puder rodar, relatar e oferecer passos manuais específicos.

## Definition of Done

1. Arquivos novos organizados conforme padrões do repo e exceções a arquivos existentes explicitamente aprovadas.
2. Cada tela tem especificação, fonte de dados, estados e testes pertinentes.
3. Nenhuma engine, refatoração ou alteração funcional da base introduzida.
4. Sem mocks como dados reais; sem recursos ou statuses inventados.
5. Sem segredos, writes inesperados ou bypass de acesso.
6. Evidência dos testes baseline/finais e lista de limitações.
7. README de entrega do módulo, instruções de acesso e rollback (desativar integração ou remover somente módulo novo, sem afetar base).

## Modelo de relatório por fase

```text
Phase:
Added files:
Existing files touched: NONE / explicitly approved list
Data sources verified:
Screens complete / partial / planned:
Baseline tests / new tests:
Regressions / limitations:
Security and read-only checks:
Integration approval needed:
Next phase recommendation:
```

## Prioridade de produto

P0 entrega a mudança de percepção com seis telas substanciais; P1 amplia a experiência operacional sem fazer a UI parecer uma promessa vazia. Nenhuma fase depende de reimplementar o canvas. Não impor prazo arbitrário antes da auditoria real.
