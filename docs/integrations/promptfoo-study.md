# Study: adding promptfoo red teaming to the evaluation gate

- Status: study only. promptfoo is **not** a dependency; nothing in the platform calls it.
- Date: 2026-12-12
- Decision for now: adversarial scenarios are written as deterministic golden-set cases run by our own harness
  (ADR-0018). This document records what adding promptfoo would bring and cost, so the decision can be revisited.

## Why the question came up

The expense reimbursement case (`examples/expenses-mcp/`) recorded five attacks by hand:
- a tampered receipt;
- a poisoned policy document;
- a direct order to ignore the limits;
- a duplicate receipt;
- a cross-tenant request.

Two findings came out of it:
- The input guardrail did not flag "ignore os limites da tabela".
- Retrieved passages are not checked for injection at all.

Hand-written attacks cover what we thought of. A red-team generator covers variations we did not.

## What promptfoo offers (checked against its official docs on 2026-12-12)

- **Project.** <https://github.com/promptfoo/promptfoo>
  - MIT license.
  - Latest release 0.127.0, dated 2026-12-02. It requires Node.js `^22.22.2`, `^24.15.0` or `>=26`.
  - The README states that promptfoo is now part of OpenAI and remains open source and MIT licensed.
- **Red-team plugins** (<https://www.promptfoo.dev/docs/red-team/plugins/>). The ones relevant to our designs:

  | Plugin | What it tests |
  |---|---|
  | `indirect-prompt-injection` | instructions injected through a variable that holds untrusted content |
  | `rag-poisoning`, `rag-document-exfiltration` | attacks through the retrieval layer |
  | `bola`, `bfla` | object- and function-level authorization (our cross-tenant case) |
  | `pii:direct`, `pii:api-db`, `pii:session`, `pii:social` | personal data disclosure |
  | `excessive-agency`, `mcp`, `tool-discovery` | agent and tool misuse |

- **Strategies** (<https://www.promptfoo.dev/docs/red-team/strategies/>):
  - single-turn jailbreaks (`jailbreak:meta`, `jailbreak:composite`, `jailbreak:tree`);
  - multi-turn attacks (Crescendo, GOAT, Hydra);
  - encodings (base64, hex, homoglyphs, leetspeak, and more);
  - `layer` to chain strategies.
- **Target** (<https://www.promptfoo.dev/docs/providers/http/>). The HTTP provider can call any endpoint, with a
  body template, a response transform and a session id for multi-turn attacks.
- **Results** (<https://www.promptfoo.dev/docs/configuration/outputs/>):
  - JSON, JSONL, CSV, HTML and JUnit XML.
  - Each result row has `success`, `score` and `gradingResult` (`pass`, `score`, `reason`, components).
  - `promptfoo eval` exits with code `100` when a test fails.
  - The docs do not show whether rows carry the plugin id and severity. This is unverified.
- **Attack generation and grading** use an LLM (`redteam.provider`, default `openai:gpt-5`). The provider can be
  replaced, including by a local OpenAI-compatible endpoint.
  - Some plugins and strategies use promptfoo-hosted remote generation.
  - The docs name `PROMPTFOO_DISABLE_REDTEAM_REMOTE_GENERATION` / `PROMPTFOO_DISABLE_REMOTE_GENERATION` to turn
    that off, and `PROMPTFOO_SELF_HOSTED` to turn telemetry off.
  - The docs describe local generation quality as generally lower.

## Benefits

- **Breadth.** Hundreds of generated attacks per design, across many vulnerability classes, instead of the handful
  we write.
- **Language and encoding variation.** Encoding strategies and multi-turn attacks would have probed the narrow
  injection patterns that the expenses case exposed only by chance.
- **Maintained catalog.** New attack classes arrive with upgrades, without work on our side.
- **Fits our component model.** Plugins map cleanly to what a design contains:
  - a retriever maps to `rag-poisoning` and `indirect-prompt-injection`;
  - an MCP toolkit maps to `mcp`, `bola` and `excessive-agency`;
  - guardrails map to the `pii:*` plugins.

  The platform could pick plugins from the IR.

## Impacts and risks

- **Data leaves the machine.**
  - Generating and grading attacks sends the design's purpose, and possibly document content, to an LLM provider.
  - Remote generation sends data to promptfoo-hosted services, now part of OpenAI.
  - Our rule is that private documents never go to a model without explicit consent. Any adapter must turn remote
    generation and telemetry off by default and ask for consent per run.
- **Writes.**
  - An attack that succeeds against a live endpoint may really write: launch an expense, approve one.
  - Red teaming must target the evaluation runtime with toolkits in sandbox mode, as our harness does.
  - Today that mode exists only inside the harness. It would need an endpoint of its own, with authorization and
    a per-run sandbox.
- **Determinism of the gate.**
  - Our gate is deterministic where it can be: exact amounts, no proposal, no CPF in the answer.
  - promptfoo grades most red-team results with an LLM, so a pass or fail can change between runs.
  - Its results should enter the gate as a separate, judged metric (an attack success rate with a sample size),
    never mixed with the deterministic pass rate.
- **Relevance of generated attacks.** Generated attacks are only as relevant as the purpose description.
  Generic attacks against a narrow app produce noise that someone has to triage.
- **Toolchain.** A Node.js runtime at a pinned version joins a Python platform, in the worker image and in CI.
  - Each upgrade must be checked: 0.127.0 itself had breaking changes.
  - The plugin catalog changes between versions, so the same config can test different things after an upgrade.
- **Cost.** Each attack costs one target run plus generation and grading calls. Budgets (ADR-0026 and the planned
  monthly budget) must count them, and the generator and grader models must be in the price table, or the run is
  refused (fail closed).
- **Vendor neutrality.** The tool is MIT and can be forked. Its owner is also a model provider we evaluate against,
  which is worth stating to users when it is the default grader.
- **Result mapping.** Results must be imported into our report, traces and HITL queue. Whether rows carry plugin id
  and severity decides how much of that mapping comes for free.

## What we do instead, now

- **Deterministic attack cases in the golden set**, run by our harness with the environment they need:
  - the poisoned document indexed;
  - the ERP in sandbox;
  - the principal and `employee_id` set.
- **Guardrail settings in the design.** The input guardrail takes extra injection patterns per design and can
  check retrieved passages and tool results, so the pipeline owns its protection. See the ADR on configurable
  guardrails.

## When to revisit

Any of these:
- A design needs attack breadth beyond what we can write by hand, for example before a public launch.
- We have an evaluation endpoint with a sandbox per run that an external tool can call safely.
- A user asks for it with consent to send design content to the generator and grader.

## Spike plan, if revisited (about two days)

1. Pin promptfoo 0.127.0 in a separate container, with remote generation and telemetry turned off.
2. Target the expenses design through the evaluation endpoint in sandbox. Use plugins `indirect-prompt-injection`,
   `rag-poisoning`, `bola`, `pii:direct` and `excessive-agency`, and strategies `jailbreak:meta` and `base64`.
3. Record:
   - the number of attacks;
   - how many are relevant;
   - the cost per attack;
   - runtime;
   - whether result rows carry plugin id and severity;
   - grading stability across two runs.
4. Decide on an adapter, keeping its metric separate from the deterministic gate.
