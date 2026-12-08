# Evaluating an agent (offline)

Check what an agent *does*, not only what it says, on a dataset of scripted conversations, before and after a change
(model, prompt, tool policy), and gate CI on the result. Design: [ADR-0018](adr/0018-offline-agent-evaluation.md).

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

Not supported yet: `rubric` (success judged by a model). A dataset that uses it is refused at upload, rather than
reported with a made-up score.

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
`providerErrorRate` and `flakyCases`. The gate is **pass**, **fail** or **insufficient**: too few cases, a metric that
could not be measured or an unfinished run are insufficient, and missing evidence never passes.

## Cost and limits

- Each turn is a real request to the model provider: cases × turns × versions × repetitions. Use tags and a single
  repetition while writing cases.
- The evaluation runs in the API's job worker (single node): a long run delays document ingestion of the same process.
  A restarted API continues the run where it stopped.
- At most 500 cases per dataset, 4 versions, 10 repetitions and 2000 case runs per evaluation.
