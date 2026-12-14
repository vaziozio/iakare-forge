"""Who reviewed each golden-set case (ADR-0049): stamped by the server, carried while the case is unchanged."""

from __future__ import annotations

from datetime import UTC, datetime

from iakare_core.evaluation import files
from iakare_core.evaluation.models import Case, dataset_hash, stamp_reviews

T1 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
T2 = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)


def case(cid: str, question: str = "q", **extra: object) -> Case:
    return Case.model_validate({"id": cid, "turns": [{"user": question}], "generatedBy": "a model"} | extra)


def test_the_person_saving_reviewed_cases_is_their_reviewer_and_a_file_cannot_say_otherwise():
    [forged, pending] = stamp_reviews(
        [case("a", reviewed=True, reviewedBy="the-ceo", reviewedAt="2020-01-01T00:00:00Z"), case("b")], [], "ana", T1
    )
    assert (forged.reviewedBy, forged.reviewedAt) == ("ana", T1)
    assert (pending.reviewedBy, pending.reviewedAt) == (None, None)  # not reviewed: no reviewer, even if a file named one


def test_an_unchanged_reviewed_case_keeps_its_reviewer_and_a_changed_one_gets_the_new_person():
    v1 = stamp_reviews([case("a", reviewed=True), case("b", reviewed=True), case("c")], [], "ana", T1)
    v2 = stamp_reviews([case("a", reviewed=True), case("b", "edited", reviewed=True), case("c", reviewed=True)], v1, "bruno", T2)
    assert [(c.id, c.reviewedBy, c.reviewedAt) for c in v2] == [("a", "ana", T1), ("b", "bruno", T2), ("c", "bruno", T2)]


def test_cases_reviewed_before_reviewers_were_recorded_stay_unknown():
    legacy = [case("a", reviewed=True)]  # stored before ADR-0049: reviewed, nobody recorded
    [a] = stamp_reviews([case("a", reviewed=True)], legacy, "bruno", T2)
    assert a.reviewedBy is None  # never attributed to whoever saves the next version


def test_the_reviewer_is_not_content():
    stamped = stamp_reviews([case("a", reviewed=True)], [], "ana", T1)
    assert dataset_hash(stamped) == dataset_hash([case("a", reviewed=True)])


def test_spreadsheets_show_the_reviewer_and_ignore_it_on_import():
    stamped = stamp_reviews([case("a", reviewed=True)], [], "ana", T1)
    data = files.export(stamped, "csv")
    assert b"reviewedBy" in data and b"ana" in data
    [back], errors = files.parse(data, "csv")
    assert not errors and back.reviewed and back.reviewedBy is None
