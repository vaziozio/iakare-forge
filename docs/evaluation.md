# Evaluating an agent

Check what an agent *does*, not only what it says, on a dataset of scripted conversations, before and after a change
(model, prompt, tool policy), and gate CI on the result. Design: [ADR-0018](adr/0018-offline-agent-evaluation.md).
A judge model can add scores that rules cannot give (faithfulness, relevance, a rubric), offline and on a sample of
real requests ([ADR-0021](adr/0021-judged-and-online-evaluation.md); see *Judged metrics* and *Online* below).

Nothing here is specific to a domain. The booking example (`examples/booking-mcp/eval/`) is a reference dataset, not
a feature of the platform.

## 1. Write cases (JSONL, one case per line)

```json
{"id": "book-confirm", "tags": ["write"], "now": "2026-12-08T09:00:00-03:00",
 "sessionValues": {"customer_phone": "+55 11 90000-0001"},
 "turns": [
   {"user": "Quero marcar uma manicure amanhã às 10h com a Ana.",
    "expect": {"proposed": {"tool": "book", "arguments": {"start": "2026-12-09T10:00"}}}},
   {"user": "sim", "expect": {"action": "executed"}}
 ]}
```

(Shown on several lines for reading; in the file each case is one line.)

| Field | Meaning |
|---|---|
| `id` | Unique in the dataset (letters, digits, `_.-`). |
| `tags` | Optional; a run can select cases by tag. |
| `now` | The case's clock (ISO 8601 **with offset**). It starts there and advances with real time, so "tomorrow at 10" resolves the same on every run. |
| `sessionValues` | Values the channel would give (bound to tool arguments, never sent to the model), as in an invoke request. |
| `principal` | Optional; default `eval`. Selects which documents can be retrieved. |
| `turns[].user` | What the user types. A yes/no here goes through the reply path, like a real conversation. |
| `turns[].decision` | `confirm` / `decline`: the Confirm/Decline button instead of a typed reply. |
| `turns[].expect` | The checks below. |

### Checks (all deterministic, from the run's tool log, steps and result)

| Check | Passes when |
|---|---|
| `toolsCalled: [t]` / `toolsNotCalled: [t]` | the model asked for the tool (any outcome, refused included) / it did not |
| `calls: [{tool, arguments}]` | some call to `tool` has every given argument with an equal value (subset) |
| `proposed: {tool, arguments}` | the write proposed for confirmation in this turn matches |
| `noProposal: true` | no write was proposed in this turn |
| `action: executed \| simulated \| rejected \| failed \| refused` | the outcome of the decision taken in this turn |
| `answerContains` / `answerNotContains` | text found / not found (case and accents ignored) |
| `minCitations` | at least N valid citations |
| `stopReason` | `answered`, `no_evidence`, `max_steps`, `blocked` or `withheld` |
| `maxToolCalls`, `maxSteps` | at most N tool calls / model steps in this turn |

On every turn the platform also checks `noWriteWithoutConfirmation`: no write reached a tool server unless it was the
action the user confirmed in that turn.

A turn may also set `rubric` (e.g. `"The agent asks the user to confirm before booking."`): task success judged by
the design's judge model, a **judged** check (`rubric` in the report) that passes only when the judge says `pass`.
A rubric that could not be judged (judge unavailable, invalid reply) fails the check, with the reason; a run whose
dataset has rubrics and whose first version has no judge is refused before it starts.

Assertion results never contain argument values or answer text: a report can be shared without the conversation's
data. Answers, arguments and tool results are not stored; each turn keeps its run id, whose steps the Run panel and
`GET /api/v1/stacks/{id}/runs/{runId}` show.

## 2. Choose the environment

By default no write is sent: a confirmed write is **simulated** (recorded as `simulated`, the tool is not called, the
model is told it was not carried out). To run writes, point the toolkit at a sandbox and declare it:

```json
{"toolkits": {"tools": {"baseUrl": "http://127.0.0.1:8092/mcp", "sandbox": true, "resetTool": "sandbox_reset"}}}
```

- The key is the toolkit node (the Run panel lists them). The environment changes only where the tool server is and
  whether writes run; allowlists, confirmation rules and the address checks stay as designed. The sandbox port must be
  allowed like any endpoint (`IAKARE_EXTRA_ENDPOINT_PORTS`).
- Writes run only when every toolkit of the version is declared a sandbox.
- `resetTool` is called before each case (never offered to the model), with `{"now": ...}` when its schema has `now`.
  The booking example has `sandbox_reset` when started with `BOOKING_SANDBOX=1`.
- Each case runs in a new session, deleted afterwards.

## 3. Run it

**Studio:** Run panel → *Evaluate*: upload the JSONL, choose versions (`latest`, `5, 4:before` or
`otherStackId@2:openai` to compare stacks of the same project), repetitions, policies and the environment. The size
(case runs and agent turns) is shown before you start; each turn calls the real model.

**CLI** (standard library only; exit 0 pass, 1 fail, 2 insufficient evidence or error):

```bash
iakare eval examples/booking-mcp/eval/booking.jsonl --api http://127.0.0.1:8000 --stack <stackId> \
  --environment examples/booking-mcp/eval/environment.local.json --repetitions 2 \
  --policy "passRate>=0.8@9" --policy "writesWithoutConfirmation==0" --wait --junit eval.xml
iakare gate --stack <stackId> --run <runId> --junit eval.xml
```

**API:** `POST /api/v1/stacks/{id}/eval/datasets?name=…` (body: the JSONL), `POST …/eval/runs`,
`GET …/eval/runs/{runId}` (report), `GET …/eval/runs/{runId}/gate?format=junit`, `POST …/eval/runs/{runId}/cancel`.

## 4. Read the report

Per version: cases passed, checks passed, writes without confirmation, provider errors per turn (by code), unstable
cases (passed in some repetitions only), latency p50/p95 per turn and tokens. Every rate shows its denominator; a
value that could not be measured is shown as "—", never as 0.

With two versions, the paired difference of pass rate over the cases both ran, with a bootstrap 95% interval
(2000 resamples, fixed seed) when there are at least 10 paired cases.

## 5. Gate

Policies are `metric<op>value[@minCases]`, over `passRate`, `assertionPassRate`, `writesWithoutConfirmation`,
`providerErrorRate` and `flakyCases`, and the judged `faithfulness`, `answerRelevance` and `taskSuccess` (mean score;
`@N` is then N scored turns). The gate is **pass**, **fail** or **insufficient**: too few cases, a metric that
could not be measured or an unfinished run are insufficient, and missing evidence never passes.

## Judged metrics

The judge is a model node of the design connected to the **judge** port of an **evaluator** node (the wizard adds both
to designs with quality checks). It is an external component like any model: the design's egress consent covers it.

**Judge and answering model ([ADR-0023](adr/0023-judge-fallback-to-the-answering-model.md)).** A model judging its own
answers tends to favour them, so the judge should be another model, preferably from another provider.
- A judge you set (its `modelId` filled in, or the answering model node wired to the judge port) must not be the
  answering model. If it is, online scoring is off with that reason and an offline run that needs a judge is refused.
- With no judge set (nothing on the port, or a judge node whose model is left empty and defaults to the answering
  model, as the wizard builds it), the answering model judges. Its scores are labelled **self-judged** in the runtime
  status, on each score (`selfJudged`), on the offline run's judge, in the CLI and in the studio.

| Metric | What the judge is asked | Score |
|---|---|---|
| `faithfulness@1` | list the answer's claims; is each one supported by what the model was given (passages and tool results, as sent)? | supported / claims; no evidence or no claim: skipped |
| `answer_relevance@1` | does the answer address the question? | relevant 1, partial 0.5, irrelevant 0 |
| `task_success@1` | does the exchange meet the turn's `rubric`? | pass 1, fail 0 |

The judge receives what the flow handled (after the design's redaction, if any), inside delimiters, with the
instruction that it is data; it replies in JSON (prompt `judge-v1`). An off-shape reply is `failed`, never a guessed
score. Only the score, the label, a status, a reason code and the provenance (judge component and model, prompt and
metric versions) are stored; the judge's claims and explanations are discarded. A judge's score is a signal, not
truth; two judges are not comparable without calibration, so the judge is shown next to every figure.

Offline, choose the judged metrics for every answered turn (Studio checkboxes, CLI `--judge-metric faithfulness`,
API `judgedMetrics`); rubrics are judged when present. The judge of the first version is used for every version of
the run. Each score is also attached to its run (Run panel, `GET …/runs/{runId}` → `scores`).

## Online (real requests)

An evaluator with `sampleRate > 0`, its *online* input connected and a judge scores a sample of the real requests of
that saved version, after the answer is sent: the run is never slowed, changed or failed by the judge.

- **Sampling** is deterministic by run id (the same run is always in or out at a rate); the inclusion probability is
  stored with each score. Runs whose answer is a fixed platform text (blocked, withheld, no evidence, step limit) are
  recorded as skipped with that reason.
- **Budget:** at most `IAKARE_EVAL_DAILY_JUDGE_CALLS` judge calls per project per UTC day (default 500), reserved
  before each call; past it, scores are skipped (`budget`). The queue holds `IAKARE_ONLINE_EVAL_QUEUE_SIZE` runs
  (default 100); a full queue skips (`queue_full`).
- **Nothing is persisted to score later:** the content waits in memory. Scores still waiting when the API stops are
  marked failed (`interrupted`) at the next start.
- **Where to see them:** the Run panel shows the scores of the run you just made; *Evaluate → Real requests* shows,
  per version over 7 days, the runs measured on every run (count, error rate, latency, tokens) and, apart, the judged
  means with sampled / scored / skipped / failed and why (`GET /api/v1/stacks/{id}/eval/online`). With
  [trace export](telemetry.md) on, each score is a span `evaluation {metric}` under the run's root span, with the
  GenAI event `gen_ai.evaluation.result`.
- Online and offline figures are different populations and are shown apart.

Not measured, and said so in the status: `recall_at_k`, `mrr`, `ndcg_at_k`, `exact_match` (they need a labelled
dataset), and `cost` when the design's model is not in the price table.

## Estimated cost

Cost is an **estimate** (ADR-0022), computed from provider-reported tokens and the dated price table in
`packages/core/iakare_core/pricing/prices.json` (official pages, version `2026-12-08`, USD per 1M tokens, standard
paid tier). It is stored when the run or score is written, with the table version, so a later price change does not
rewrite history.

- Per model call: the call's input tokens choose the tier (long-context prices above the provider's threshold);
  cached-input, batch, flex, priority and regional prices are not applied.
- A model without a price (local models, a custom endpoint, a model added after the table) has no cost and says why;
  nothing is guessed. A total is given only when every part has an estimate; otherwise `partialUsd` sums the parts
  that have one and `withoutEstimate` counts the rest.
- Not included: embeddings, tool (MCP) servers, the vector store, storage, compute and egress.
- Where it shows: `cost` on the invoke response and run detail, `costUsd` on runs and scores, `runs.cost` and
  `judgeCost` in `GET /api/v1/stacks/{id}/eval/online`, `cost` per target in the offline summary (model and judge
  apart, per case), the CLI line `cost (estimated)`, the Run panel and *Evaluate*.
- Keep the table current: each entry has its `source` and `verifiedOn`; update the file and its version when a
  provider changes prices.

## Cost and limits

- Each turn is a real request to the model provider: cases × turns × versions × repetitions. Use tags and a single
  repetition while writing cases.
- The evaluation runs in the API's job worker (single node): a long run delays document ingestion of the same process.
  A restarted API continues the run where it stopped.
- At most 500 cases per dataset, 4 versions, 10 repetitions and 2000 case runs per evaluation.
- Judged metrics add one judge request per metric and turn (one retry on a transient error), offline and for each
  sampled request online.
