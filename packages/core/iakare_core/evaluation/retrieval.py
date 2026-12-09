"""Label-based metrics (spec 06; BACKLOG M4-1): recall@k, MRR and nDCG@k of the documents a turn retrieved against the
documents a dataset labels relevant, and exact match of the answer against an expected answer. Deterministic: they are
computed only where the dataset has labels, and never inferred where it has none.

The ranked unit is the document: passages of one document count once, at the rank of its first passage. A label names
a document by file name (case and accents ignored) or by id; relevance is binary.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

METRIC_VERSION = "retrieval-v1"


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip()


def ranked_documents(retrieved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for r in retrieved:
        if r["documentId"] not in seen:
            seen.add(r["documentId"])
            out.append(r)
    return out


def scores(retrieved: list[dict[str, Any]], relevant: list[str], k: int | None) -> dict[str, Any]:
    """recall@k, MRR (first relevant rank within k) and binary nDCG@k; k defaults to the number of documents
    retrieved. Only counts and ranks are kept: no file names, so a report can be shared."""
    labels = {_fold(x) for x in relevant}
    docs = ranked_documents(retrieved)
    depth = k if k is not None else len(docs)
    top = docs[:depth]
    hits = [i for i, d in enumerate(top, start=1) if _fold(d["filename"]) in labels or _fold(d["documentId"]) in labels]
    found = len(hits)
    dcg = sum(1 / math.log2(rank + 1) for rank in hits)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(labels), depth) + 1))
    return {
        "k": depth,
        "relevant": len(labels),
        "retrieved": len(docs),
        "found": found,
        "firstRank": hits[0] if hits else None,
        "recallAtK": round(found / len(labels), 4) if labels else None,
        "mrr": round(1 / hits[0], 4) if hits else 0.0,
        "ndcgAtK": round(dcg / ideal, 4) if ideal else None,
        "version": METRIC_VERSION,
    }


def normalize_answer(text: str) -> str:
    """Case, accents, punctuation and spacing ignored."""
    return " ".join(re.sub(r"[^\w\s]", " ", _fold(text)).split())


def exact_match(answer: str, expected: str) -> bool:
    return normalize_answer(answer) == normalize_answer(expected)
