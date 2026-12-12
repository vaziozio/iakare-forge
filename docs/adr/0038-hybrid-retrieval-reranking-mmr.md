# ADR-0038: Hybrid retrieval, cross-encoder reranking and MMR

- Status: accepted
- Date: 2026-12-12

## Context
`retrieval.dense` ranks passages by embedding similarity only. Two problems showed up in the retail example
(`examples/orders-mcp`):
- The default local embedder (all-minilm) is an English model. A Portuguese question that hinges on one exact word or
  number, such as "Quantas tentativas de entrega vocês fazem?", sometimes missed the one passage that states it.
- Near-duplicate passages can fill the top-k and push out a passage that answers the other half of the question.

Lexical matching (BM25), reranking with a cross-encoder and maximal marginal relevance (MMR) are the standard answers to
these. Each needed to be added without breaking existing indexes and without a hosted service the user has not chosen.

## Decision
- **New component `retrieval.hybrid@0.1.0`.** It has the same ports as `retrieval.dense`, plus an optional `reranker`
  dependency port of type `rerank.service.v1`. Its config:
  - `topK` (5): how many passages it returns.
  - `candidates` (20): how many come from each side, and the pool that reranking and MMR choose from.
  - `mmr` (off) and `mmrLambda` (0.7).
  - `tokenBudget` and `aclRequired`, as in `retrieval.dense`.

  `retrieval.dense` is unchanged.
- **Lexical vectors in every new collection.** Each point gets a sparse vector `bm25` (`iakare_runtime.lexical`,
  version `bm25-v1`):
  - Text is folded (NFKD, accents dropped, lower case) and split into letter or digit runs. Single letters and a short
    list of Portuguese and English stop words are dropped. Numbers are kept.
  - Each term is a stable 32-bit BLAKE2b hash.
  - Weights use BM25 term-frequency saturation (k1 1.2, b 0.75). Qdrant's `IDF` modifier supplies the inverse document
    frequency over the collection at query time.
  - There is no stemming and no new dependency or model.

  Building these vectors costs CPU at ingestion only.
- **Fusion in Qdrant.** The dense and lexical candidates are fused with reciprocal rank fusion (Qdrant Query API,
  `prefetch` + `FusionQuery(RRF)`). The ACL filter is applied to each prefetch and to the fused result, so ACL
  filtering stays mandatory. Hit scores are then RRF scores, not cosine similarities. Every hit is still verified
  against the database (active document, principal's ACL) before use.
- **Old indexes.** A collection built before this has no `bm25` vector.
  - Dense retrieval keeps working on it.
  - Hybrid retrieval fails with `invalid_input`: "reindex the knowledge base".
  - Incremental ingestion into an old collection writes dense vectors only, so the collection stays consistent.
  - The existing reindex builds a new versioned collection with both vectors and switches the alias atomically.
- **Reranker `reranker.tei@0.1.0`.** It calls a Hugging Face Text Embeddings Inference server (Apache-2.0) that the
  user runs: `POST {baseUrl}/rerank` with `{"query", "texts", "truncate": true}`, which answers `[{index, score}]`.
  This was checked against TEI's README and `docs/openapi.json` on 2026-12-12 (release 1.10).
  - The example model is `Alibaba-NLP/gte-multilingual-reranker-base`, listed by TEI for re-ranking and multilingual.
  - The endpoint passes the SSRF guard, redirects are not followed, and replies are capped and validated (every
    passage scored, indices in range).
  - Passages are cut to `maxPassageChars`. When the input guard redacts PII, passages are scrubbed before they are
    sent, like everything else that leaves the platform.
  - A reranker wired in the design but unavailable fails the run (`unavailable`). It is never skipped silently.
  - Compose has a `rerank` profile, CPU image by default, with the image tag configurable for a GPU.
- **MMR** (Carbonell & Goldstein, 1998). It runs on the reranker's scores when there is a reranker, otherwise on the
  fused scores. Relevance is min-max scaled to [0, 1]; similarity is the cosine of the dense vectors, which Qdrant
  returns only when `mmr` is on. With λ = 1 the order is plain relevance.
- **Trace.** The `retrieve` span records `mode=hybrid` and `candidates`. A `rerank` span records the reranker node,
  its `modelId` and the number of passages, never their text.

## Consequences
- Existing designs change nothing. Moving to hybrid needs one reindex, which the error message says.
- Hybrid adds one sparse query in Qdrant (milliseconds). With a reranker it adds one HTTP call: 20 passages took 87 ms
  on a local GPU (RTX 5060 Ti, TEI `120-1.10`, measured 2026-12-12). On CPU it is slower; measure before choosing.
- Scores in citations are RRF or reranker scores for hybrid designs, not cosine similarities. They are for ordering,
  not thresholds.
- Rejected:
  - fastembed's BM25 model: an extra dependency (ONNX runtime) for what a few lines of Python do.
  - A hosted reranker API: no key the user has chosen, and passages would leave for a third party by default.
  - Changing `retrieval.dense` in place: existing designs would change behaviour without a decision.
