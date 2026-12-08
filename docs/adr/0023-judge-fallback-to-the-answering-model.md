# ADR-0023: The answering model judges only when no judge is set

- Status: accepted
- Date: 2026-12-08

## Context
ADR-0021 takes the judge from the model node on the evaluator's `judge` port and nothing else: without one, online
scoring is off and an offline run with rubrics or judged metrics is refused. Nothing stopped a design from connecting
the answering model itself, or another node with the same provider and model, as its judge. The OpenAI evidence run
did exactly that (`gpt-6-luna` answered and judged).

A model that judges its own answers is a known source of bias. Zheng et al., "Judging LLM-as-a-Judge with MT-Bench and
Chatbot Arena" (2023, arXiv:2306.05685) report self-enhancement bias. Panickssery et al., "LLM Evaluators Recognize and
Favor Their Own Generations" (2024, arXiv:2404.13076) find that models recognise their own outputs and score them
higher. A judge from another model, preferably another provider, is the better default. But some users have only one
provider key, and requiring a second model would leave them with no quality signal at all.

## Decision
- **A judge the user set must be a different model.** The judge is "set" when its node's `modelId` is filled in, or
  when the answering model node itself is wired to the `judge` port. If it then resolves to the answering model (the
  same node, or the same component and `modelId`; for `model.openai-compatible`, also the same `baseUrl`), online
  scoring is off with that reason, and an offline run that needs a judge is refused with it. The fix is a different
  model, or clearing the judge.
- **No judge set: the answering model judges, marked as such.** With nothing on the port, the evaluator uses the
  answering model node (its credential, its model). A judge node whose `modelId` is left empty and whose documented
  default is the answering model (what the wizard builds today: same provider, no model chosen) is the same case: it
  judges, marked self-judged. These are the only ways the same model judges. Every place that names the judge says it
  is **self-judged**:
  - the runtime status (`judge.selfJudged`);
  - each score (`eval_scores.self_judged`, migration 0008, `selfJudged`);
  - the offline run's frozen judge (`judge.selfJudged`);
  - the CLI, the Run panel and *Evaluate*.
- **Explicit judge problems stay visible.** A judge node with a missing required setting keeps the current behaviour:
  online scoring off with the reason; it does not fall back to the answering model (the user asked for another judge).
- Scores from a self-judged run and from another judge are not comparable; the summary lists the judge of each score.

## Consequences
- The manicure OpenAI evidence stack (judge `gpt-6-luna` set explicitly, answering model `gpt-6-luna`) now has online
  scoring off until its judge is changed or cleared. This is intended.
- Wizard designs keep working, self-judged and labelled, until the user picks a judge model. Suggesting a judge from
  another model or provider in the wizard is a follow-up.
- A design with only one provider gets judged metrics without wiring a judge, at the cost of a known bias that is
  labelled on every score.
- No change to the judge prompt, metrics, sampling, budget or cost (ADR-0021, ADR-0022). A self-judged score is
  priced like any other judge call.
