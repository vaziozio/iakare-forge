"""Label-based metrics (ADR-0029): recall@k, MRR, nDCG@k by document, exact match; gated on labeled turns only."""

from __future__ import annotations

import pytest

from iakare_core.evaluation import retrieval
from iakare_core.evaluation.models import Expect
from iakare_core.evaluation.report import Policy, gate, summarize


def doc(i: str, name: str | None = None) -> dict[str, str]:
    return {"documentId": i, "filename": name or f"{i}.pdf"}


RANKED = [doc("a"), doc("a"), doc("b", "Política de Reembolso.PDF"), doc("c"), doc("d")]


def test_scores_rank_documents_not_passages_and_match_labels_loosely() -> None:
    s = retrieval.scores(RANKED, ["politica de reembolso.pdf", "d"], k=None)
    assert (s["retrieved"], s["k"], s["found"], s["firstRank"]) == (4, 4, 2, 2)  # a's two passages count once
    assert s["recallAtK"] == 1.0 and s["mrr"] == 0.5
    expected = (1 / 1.5849625 + 1 / 2.3219281) / (1 + 1 / 1.5849625)  # hits at ranks 2 and 4, ideal at 1 and 2
    assert s["ndcgAtK"] == pytest.approx(expected, abs=1e-4)
    cut = retrieval.scores(RANKED, ["politica de reembolso.pdf", "d"], k=2)
    assert cut["recallAtK"] == 0.5 and cut["mrr"] == 0.5
    miss = retrieval.scores(RANKED, ["nowhere.pdf"], k=3)
    assert (miss["recallAtK"], miss["mrr"], miss["ndcgAtK"], miss["firstRank"]) == (0.0, 0.0, 0.0, None)
    assert "filename" not in str(miss) and "reembolso" not in str(s).lower()  # counts and ranks only


def test_exact_match_ignores_case_accents_punctuation_and_spacing() -> None:
    assert retrieval.exact_match("  Cinco dias úteis. ", "cinco dias uteis")
    assert not retrieval.exact_match("Cinco dias úteis, normalmente", "cinco dias uteis")
    with pytest.raises(ValueError, match="retrievalK needs relevantDocuments"):
        Expect(retrievalK=3)


def labeled_row(case: str, recall: float | None, exact: bool | None, *, skipped: bool = False) -> dict:
    turn: dict = {"turn": 1, "latencyMs": 10, "inputTokens": 1, "outputTokens": 1, "errorCode": None, "assertions": []}
    if skipped:
        turn["retrieval"] = {"status": "skipped", "reason": "the design does not retrieve"}
    elif recall is not None:
        turn["retrieval"] = {"status": "evaluated", "recallAtK": recall, "mrr": recall, "ndcgAtK": recall}
    if exact is not None:
        turn["exactMatch"] = exact
    return {"target": "v1", "caseId": case, "repetition": 1, "passed": True, "errorCode": None, "turns": [turn]}


def test_summary_and_gate_use_labeled_turns_only() -> None:
    rows = [
        labeled_row("a", 1.0, True),
        labeled_row("b", 0.5, False),
        labeled_row("c", None, None),
        labeled_row("d", None, None, skipped=True),
    ]
    s = summarize(rows, 1)
    assert s["recallAtK"] == {"value": 0.75, "measured": 2} and s["exactMatch"] == {"value": 0.5, "measured": 2}
    assert s["labelsSkipped"] == 1
    assert summarize([labeled_row("c", None, None)], 1)["recallAtK"] is None  # no labels: not measured, never zero
    ok = gate({"v1": s}, [Policy(metric="recallAtK", op=">=", value=0.7, minCases=2)], complete=True)
    assert ok["status"] == "pass"
    few = gate({"v1": s}, [Policy(metric="recallAtK", op=">=", value=0.7, minCases=3)], complete=True)
    assert few["status"] == "insufficient" and "2 labeled turn(s)" in few["checks"][0]["reason"]
    assert gate({"v1": s}, [Policy(metric="exactMatch", op=">=", value=0.9)], complete=True)["status"] == "fail"
