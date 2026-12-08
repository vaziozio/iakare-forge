# ADR-0021: Judged metrics and online evaluation

- Status: accepted
- Date: 2026-12-08

## Context
ADR-0018 evaluates agents offline with deterministic checks only; a rubric is refused as unsupported. BACKLOG M4-1 asks
for a judge subset with recorded provenance (dataset version, judge model, prompt version), and for online evaluation:
sample real requests at the design's `sampleRate`, score them in the background and attach the scores to the trace.
Spec 06 sets the rules: sampling deterministic by trace id with the inclusion probability recorded; evaluation off the
critical path; a bounded queue with a drop counter; no duplicate scoring; a budget per project and day with a hard cap
reserved before the call; sampled, eligible, evaluated, skipped and failed kept apart; a judge failure never changes
the application's behaviour; judges are subject to bias and prompt injection (delimiters, structured output, rubric).

The design already describes this: the wizard adds an `evaluator.bundle` node (`sampleRate`, `metrics`) fed by the
telemetry node, and, for document designs, a judge model connected to its `judge` port. The node is `planned`: nothing
runs. Runs do not keep their content (ADR-0019), so a judge can only see a run's content while the run is in memory.

Verified on 2026-12-08: the OTel GenAI conventions moved to `open-telemetry/semantic-conventions-genai` (status
Development; `opentelemetry-semantic-conventions` 0.67b1 still ships the names, marked deprecated there, unchanged).
A score is the event `gen_ai.evaluation.result` (`gen_ai.evaluation.name` required; `score.value`, `score.label`,
`error.type` conditionally; `explanation` recommended), parented to the span of the evaluated operation.

## Decision
- **The judge is a model node of the design**, connected to the evaluator's `judge` port: any model component the
  runtime supports, with its own credential reference. It is an external component like any other model, so the
  harness's egress consent rule already covers it. Judge requests use a versioned prompt (`judge-v1`), the content
  inside delimiters with the instruction that it is data, JSON output, temperature 0 where the provider honours it,
  one retry on a transient error.
- **Metrics in this version** (each with an id and a version):
  - `faithfulness@1`: the judge lists the answer's claims and says for each one whether the evidence the model was
    given (retrieved passages and tool results, as sent) supports it; score = supported / claims. No evidence:
    skipped (`no_context`); no claim: skipped (`no_claims`). Not a truth detector.
  - `answer_relevance@1`: `relevant` / `partial` / `irrelevant` → 1 / 0.5 / 0.
  - `task_success@1`: a turn's `rubric` in an offline case; `pass` / `fail` → 1 / 0, counted as a judged assertion.
  - Measured on every run, not sampled: `latency`, `error_rate`, `token_usage`, from the run rows.
  - Not measured, said so: `cost` (no price source), `recall_at_k`, `mrr`, `ndcg_at_k`, `exact_match` (they need a
    labelled dataset; agent datasets have no relevance labels yet).
- **The judge sees what the flow handled, and nothing is stored.** The question and evidence as the answering model
  received them (after the design's redaction, if any) and the answer as returned. They stay in memory until scored,
  never in the database, logs or traces. Stored per score: metric and version, score, label, status and reason code,
  judge component and model, prompt version, inclusion probability, tokens and latency of the judge call. The judge's
  claims and explanations are not stored.
- **Online.** A saved version whose `evaluator.bundle` has `sampleRate > 0` and a connected `online` input samples its
  runs: sampled when `sha256(run id)` as a fraction is below `sampleRate` (the inclusion probability is recorded).
  Only succeeded runs are eligible; a sampled run whose answer is a fixed platform text (blocked, withheld, no
  evidence, step limit) is skipped with that reason. Scoring runs in the API process after the response, through a
  bounded queue (full queue: dropped and counted). One score per run, metric and source (unique), so a retry never
  scores twice; scores still queued when the process stops are marked failed (`interrupted`) at the next start. A daily
  cap of judge calls per project (`IAKARE_EVAL_DAILY_JUDGE_CALLS`, default 500) is reserved before each call; past it,
  scores are skipped (`budget`). Missing judge or no judged metric: online scoring is off, and the status says why.
- **Offline.** A dataset turn may set `rubric`; a run may ask for `judgedMetrics` on every answered turn. The judge
  is the evaluator's judge of the first target and is frozen for every target of the run; its provenance is stored
  with the run. A run that needs a judge and has none is refused before it starts. Gate policies accept
  `faithfulness`, `answerRelevance` and `taskSuccess` (mean score; `minCases` is then the minimum number of scored
  turns; skipped and failed scores are reported, never counted as passes).
- **Scores on the trace.** With OTel export on (ADR-0019), each score becomes a span `evaluation {metric}`, a child of
  the run's root span (whose span id is derived from the run id), with the event `gen_ai.evaluation.result`
  (`gen_ai.evaluation.name`, `score.value`, `score.label`, `error.type`) and the provenance under `iakare.evaluation.*`;
  no explanation. The studio shows a run's scores in the Run panel and per-version online figures in Evaluate.
- Online and offline figures are shown apart: they are different populations.

## Consequences
- A design's evaluator node now does something; its runs cost judge calls, bounded by the sample rate and the cap.
- Online scores of runs served before a restart may be lost (`interrupted`), by design: content is never persisted.
- LLM judges are signals, not truth: different judges are not comparable without calibration, and the judge model is
  shown next to every figure. Human review sampling and calibration sets are not in this version.
- Not in this version: label-based retrieval metrics, cost, Langfuse score write-back through its API.
