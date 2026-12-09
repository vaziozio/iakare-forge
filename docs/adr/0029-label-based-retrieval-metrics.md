# ADR-0029: Label-based retrieval metrics and exact match

- Status: accepted
- Date: 2026-12-08

## Context
Spec 06 lists recall@k, MRR, nDCG@k and exact match in the MVP. They need ranked document IDs and relevance labels,
and the spec says "não inferir ground truth inexistente" (do not infer ground truth that does not exist). Spec 11
asks for gold queries with relevant documents and expected answers, and for evaluating the index apart from the
generation. BACKLOG M4-1 still listed these metrics as open.

## Decision
**Labels in the dataset.** A turn's `expect` may carry:
- `relevantDocuments`: the documents a correct retrieval finds, by file name (case and accents ignored) or by
  document id. At most 20.
- `retrievalK`: the depth k. The default is every document the turn retrieved. Setting it needs labels.
- `expectedAnswer`: the answer an exact match compares with. Case, accents, punctuation and spacing are ignored.

These are **metrics, not assertions**: they do not change a case's pass or fail, and do not count in
`assertionPassRate`. A policy gates on them.

**What is ranked.** The verified passages of the turn, in the retriever's order, after the ACL check and before the
token budget cuts them. The ranked unit is the document: the passages of one document count once, at the rank of
its first passage. Relevance is binary.

**The metrics** (`iakare_core/evaluation/retrieval.py`, version `retrieval-v1`):
- recall@k: relevant documents found in the top k, divided by the relevant documents;
- MRR: 1 / the rank of the first relevant document within k (0 when none);
- nDCG@k: binary gains, ideal DCG over min(relevant, k);
- exact match: true or false.

**Where labels cannot be measured** nothing is invented:
- a design without retrieval records `{"status": "skipped", "reason": "the design does not retrieve"}`, counted
  in `labelsSkipped`, never as a zero;
- a turn that failed has no scores;
- a dataset without labels gives `null` metrics.

**Report and gate.**
- Each turn stores counts and ranks only: k, relevant, retrieved, found, first rank. Never file names, so a report
  can be shared.
- The summary gives each metric's mean and how many labeled turns were measured.
- Policies use `recallAtK`, `mrr`, `ndcgAtK` and `exactMatch`. `@N` means N measured labeled turns, otherwise
  the gate is *insufficient*.

**Privacy.** The ranked list is in memory on the run result, like the tool arguments of ADR-0018. It is not in
spans, the database or the API response.

## Not in this ADR
- Graded relevance (0–3), precision@k, and passage-level labels.
- Evaluating the retriever alone, without the agent.
- Online label-based metrics: real traffic has no labels.
