"""Lexical (BM25) sparse vectors for hybrid retrieval (ADR-0038).

A passage becomes a sparse vector: one index per distinct term (a stable 32-bit hash of the term), weighted with
BM25's term-frequency saturation. The collection's sparse vector uses Qdrant's IDF modifier, so the inverse document
frequency is computed by the server over the collection at query time. A query weighs each distinct term 1; the dot
product then gives the BM25 score. Pure Python, no model and no dependency.

Text is folded before splitting: Unicode NFKD, accents dropped, lower case. Tokens are runs of letters and digits.
Single letters and a short list of Portuguese and English stop words are dropped; numbers are kept ("3 tentativas").
There is no stemming, so a plural and its singular are different terms; the dense side covers paraphrase.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter

LEXICAL_VERSION = "bm25-v1"  # tokenizer + weighting; a change needs a reindex
SPARSE_NAME = "bm25"  # the sparse vector's name in a collection
K1 = 1.2
B = 0.75
AVG_LEN = 120.0  # assumed average passage length in tokens (a ~512-token chunk keeps ~120 content terms)

STOP_WORDS = frozenset(
    """
    a o as os um uma uns umas de da do das dos em na no nas nos por pela pelo pelas pelos para pra com sem
    e ou mas que se ao aos ja ha eu voce voces ele ela eles elas meu minha meus minhas seu sua seus suas
    isso isto esse essa este esta aquele aquela me te lhe nos vos foi ser sao era tem ter como mais muito
    the an of to in on at by for with from and or but is are was were be been it its this that these those
    i you he she we they my your our their me him her us them do does did not no can will would should
    """.split()  # noqa: SIM905 - a word list is easier to review as text
)

_TOKEN = re.compile(r"[a-z0-9]+")


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def terms(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(fold(text)) if (len(t) > 1 or t.isdigit()) and t not in STOP_WORDS]


def term_index(term: str) -> int:
    """Stable across processes and versions (Python's hash() is salted per process)."""
    return int.from_bytes(hashlib.blake2b(term.encode("utf-8"), digest_size=4).digest(), "big")


def _sparse(weights: dict[int, float]) -> tuple[list[int], list[float]]:
    items = sorted(weights.items())
    return [i for i, _ in items], [w for _, w in items]


def document_vector(text: str) -> tuple[list[int], list[float]]:
    """(indices, values) of a passage. Two terms with the same hash add up (rare with 32 bits)."""
    tokens = terms(text)
    if not tokens:
        return [], []
    norm = K1 * (1 - B + B * len(tokens) / AVG_LEN)
    weights: dict[int, float] = {}
    for term, tf in Counter(tokens).items():
        i = term_index(term)
        weights[i] = weights.get(i, 0.0) + tf * (K1 + 1) / (tf + norm)
    return _sparse(weights)


def query_vector(text: str) -> tuple[list[int], list[float]]:
    """(indices, values) of a query: each distinct term once, weight 1."""
    return _sparse({term_index(t): 1.0 for t in set(terms(text))})
