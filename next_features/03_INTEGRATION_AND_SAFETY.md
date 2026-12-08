# 03 — Integration contract and non-regression strategy

## 1. Regra absoluta de preservação

O workspace deve ser aditivo. Não editar arquivos de implementação existentes, design global, dependências, lockfile, migrations, APIs, stores, runtime, workflows, autenticação, testes existentes ou configuração de deploy como parte automática do trabalho. Não substituir ou mover o canvas. Não executar formatação em massa, upgrades ou limpeza de código. Não reverter mudanças locais do usuário.

**Exceção não pré-autorizada:** registrar os arquivos mínimos de roteamento/navegação que precisariam de alteração para tornar o workspace acessível. Preferir uma extensão já suportada; se inexistente, propor diff mínimo separado e pedir aprovação antes de tocar arquivos existentes. Enquanto isso, entregar o módulo isolado, com instrução de integração e testes próprios. Não afirmar que o workspace está conectado se esse passo estiver pendente.

## 2. Auditoria inicial read-only

Antes de implementar:

- Ler README, instruções do repo, árvore de arquivos, manifests, configuração de roteamento, design system e testes.
- Registrar `git status --short` e branch/commit de referência. Não criar commits, branches ou stash automaticamente. Preservar alterações não commitadas e arquivos não rastreados.
- Mapear rota atual, fluxo principal, fonte de dados do canvas, modelos/types, adapters, dados de integração, autorização, traces, métricas, validação, versionamento e deployment.
- Identificar mecanismo existente de extensões/feature flags. Registrar entradas/saídas reais e permissões, sem copiar segredos.
- Executar testes existentes e smoke baseline pelo comando do projeto, se seguro. Registrar falhas pré-existentes, sem corrigi-las como parte desta tarefa.
- Produzir `integration-map.md`: tela | fonte concreta (arquivo/símbolo/rota) | capacidade verificada | restrição de autorização | estado fallback | integração necessária.

Nenhum nome de módulo, componente ou endpoint neste plano representa descoberta do código atual.

## 3. Organização conceitual do novo módulo

Adaptar aos padrões locais; exemplo ilustrativo:

```text
engineering-workspace/           # somente arquivos novos
  shell/
  screens/
  components/
  adapters/
  types/
  examples/                      # fixtures isoladas, não usadas em produção
  tests/
  README.md
```

Não adicionar segundo framework, dependências externas ou pacote novo se o stack atual for suficiente. Não duplicar runtime. Reutilizar componentes públicos já existentes por importação, sem editar seu código. Evitar acesso a internals instáveis.

## 4. Fronteira de dados read-only

```text
Existing product (unchanged)
    existing authorized selectors / APIs / exported metadata
                 |
         read-only adapters
                 |
       typed workspace view models
                 |
         new workspace screens
```

Contrato conceitual dos view models (adaptar à linguagem real):

```ts
type EvidenceState = 'connected' | 'derived' | 'not_connected' |
  'unavailable' | 'forbidden' | 'example_only';

type Evidence<T> = {
  state: EvidenceState;
  value?: T;
  source?: { label: string; reference?: string; observedAt?: string };
  limitations?: string[];
};

type ResourceView = {
  id: string;
  label: string;
  kind: string;
  provider?: string;
  configuration: Evidence<Record<string, unknown>>;
  relationships: Evidence<Array<{ targetId: string; kind: string }>>;
};
```

Esses tipos são exclusivos da camada de apresentação, não mudanças em domínio ou API. Validação de entrada do adapter deve lidar com formatos incompletos; estados desconhecidos permanecem desconhecidos. Não transformar listas vazias de fonte indisponível em ausência de recursos. Nunca atribuir timestamp de carregamento como timestamp de observação.

## 5. Safety checklist

- Respeitar a autorização e o escopo de projeto/tenant das APIs existentes. Nenhum novo acesso direto ao banco, bypass de RBAC ou leitura de dados de outros contextos.
- Minimizar dados no cliente; não carregar segredos para depois ocultá-los visualmente. Se fonte não oferece payload seguro e autorizado, não conectar a tela.
- Renderizar manifestos/texto como conteúdo escapado, nunca HTML executável. Redigir URLs e exemplos; evitar copiar tokens, prompts e PII para logs/exportações.
- Não efetuar chamadas a provedores, probes de egress, execução de MCP, criação de golden sets, deploy ou testes externos como efeito colateral de abrir uma tela.
- Não persistir novos dados ou gravar configuração existente. Estados de UI locais podem ser efêmeros. Sem analytics novos por padrão.
- Nenhuma fixture mock é carregada em workspace real. Exemplos são um modo explicitamente separado, com aviso permanente.
- Reutilizar mecanismos de cancelamento/timeout/fetch existentes; evitar polling agressivo, loops de fetch e sobrecarga do backend.
- Sem afirmação de segurança, compliance ou produção a partir de mera presença de campos.

## 6. Feature flag e rollout

Reutilizar feature flag existente se aplicável, sem alterar comportamento default. Caso não exista, não criar sistema global de flags: usar uma rota opt-in já extensível ou manter o módulo isolado até aprovação do wiring. A rota de entrada antiga permanece igual. Se houver UI de acesso nova, uma única entrada discreta `Engineering workspace` é a alteração sugerida, somente com aprovação do diff de integração. Nenhuma mudança automática da landing page.

## 7. Garantias verificáveis

No final de cada fase:

- `git diff --name-status` e `git status --short` revisados contra baseline; arquivos originais continuam byte a byte quando não houver exceção aprovada. Considerar alterações anteriores do usuário.
- Testes existentes intactos e resultados comparados com baseline; novos testes isolados.
- Smoke test do fluxo antigo (abrir canvas, editar/salvar/executar conforme funcionalidade já comprovada e ambiente seguro). Preferir testes de fixture/sandbox; nunca executar side effects reais para testar.
- Se o agente não puder executar UI/E2E ou algum teste, relatar exatamente o que não foi validado.
- Revisar estado de permissões, ausência de segredos e read-only das novas telas.

## 8. Futuro deliberadamente separado

Architecture as Code canônico, CUE/JSON Schema formal, policy-as-code/OPA, egress enforcement, static validator, plan/apply, advisor, deploy engine e CI/CD são possíveis expansões futuras. Esta entrega apenas deixa espaço conceitual e evidencia suporte atual. Qualquer engine futura exige design separado, revisão e autorização; nenhum stub silenciosamente vira dependência obrigatória.
