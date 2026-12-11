"""HITL actions (ADR-0034): the review queue, a golden set read for review, the source check, and saving a review as a
new dataset version through the existing upload route."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.examples.test_imdb_parser import FILMS, _csv
from tests.integration.test_parser_service_api import _design, _stack, _upload, rt  # noqa: F401 (rt is a fixture)

GENERATOR = "script:test-golden@1"


def _case(case_id: str, question: str, *, contains: list[str] | None = None, docs: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    expect: dict[str, Any] = {}
    if contains:
        expect["answerContains"] = contains
    if docs:
        expect["relevantDocuments"] = docs
    return {"id": case_id, "turns": [{"user": question, "expect": expect}], "generatedBy": GENERATOR} | extra


def _save(client: TestClient, sid: str, name: str, cases: list[dict[str, Any]]) -> dict[str, Any]:
    r = client.post(f"/api/v1/stacks/{sid}/eval/datasets", params={"name": name, "format": "json"}, json=cases)
    assert r.status_code in (200, 201), r.text
    return dict(r.json())


def test_the_queue_lists_unreviewed_golden_sets_and_a_review_clears_it(rt):  # noqa: F811
    client, _, _, drain = rt
    sid = _stack(client, _design())
    assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 201
    drain()
    cases = [
        _case("most-voted", "Which 2011 film had the most votes?", contains=["Film 2"], docs=["imdb-movies-2011.csv"]),
        _case("wrong-label", "Which 2011 film had the most votes?", contains=["Film 99"], docs=["imdb-movies-2011.csv"]),
        _case("other-year", "Which 2030 film had the most votes?", contains=["Film 2"], docs=["imdb-movies-2030.csv"]),
        {"id": "by-hand", "turns": [{"user": "Hello?"}]},
        _case("film-1", "Which film had the best rating?", contains=["Film 1"], docs=["imdb-movies-2011.csv"]),
    ]
    first = _save(client, sid, "golden", cases)
    _save(client, sid, "reviewed-set", [{**cases[0], "reviewed": True}])  # nothing left to review: not listed

    queue = client.get("/api/v1/review/queue").json()
    assert [(i["kind"], i["name"], i["version"], i["cases"], i["unreviewed"]) for i in queue["items"]] == [
        ("golden_set", "golden", 1, 5, 4)
    ]
    item = queue["items"][0]
    assert item["stackId"] == sid and item["projectName"] == "imdb" and item["datasetId"] == first["id"]
    assert queue["notIncluded"]

    detail = client.get(f"/api/v1/review/golden-sets/{first['id']}").json()
    assert [c["id"] for c in detail["items"]] == ["most-voted", "wrong-label", "other-year", "by-hand", "film-1"]
    assert detail["latestVersion"] == 1 and detail["stackName"] == "imdb"

    def sources(case_id: str, principal: str = "local-user") -> dict[str, Any]:
        r = client.get(
            f"/api/v1/review/golden-sets/{first['id']}/sources", params={"caseId": case_id}, headers={"X-Iakare-Principal": principal}
        )
        assert r.status_code == 200, r.text
        return dict(r.json())

    right = sources("most-voted")
    assert right["documents"] == ["imdb-movies-2011.csv"] and right["passages"]
    assert all("Film 2" in p["text"] and p["matched"] == ["Film 2"] for p in right["passages"])
    # A wrong label: the cited document has no passage with the expected text.
    wrong = sources("wrong-label")
    assert wrong["documents"] == ["imdb-movies-2011.csv"] and wrong["passages"] == []
    # A cited document that is not in the knowledge base is reported as missing.
    assert sources("other-year")["missing"] == ["imdb-movies-2030.csv"]
    assert sources("by-hand")["passages"] == [] and sources("by-hand")["terms"] == []
    # Whole words only: "Film 1" (too few votes to be listed) is not found inside "Film 10" ... "Film 19".
    film_1 = sources("film-1")
    assert film_1["passages"] == [] and film_1["documents"] == ["imdb-movies-2011.csv"]
    assert client.get(f"/api/v1/review/golden-sets/{first['id']}/sources", params={"caseId": "nope"}).status_code == 404

    # The review is saved as version 2 through the upload route: approved and edited cases reviewed, one rejected.
    reviewed = [{**cases[0], "reviewed": True}, {**cases[2], "reviewed": True}, cases[3]]
    second = _save(client, sid, "golden", reviewed)
    assert second["version"] == 2 and second["unreviewedGenerated"] == 0
    assert client.get("/api/v1/review/queue").json()["items"] == []
    # The earlier version is unchanged and still readable.
    assert client.get(f"/api/v1/review/golden-sets/{first['id']}").json()["latestVersion"] == 2


def test_the_source_check_never_shows_a_document_the_reviewer_cannot_read(rt):  # noqa: F811
    client, _, _, drain = rt
    sid = _stack(client, _design(), name="private")
    r = client.post(
        f"/api/v1/stacks/{sid}/knowledge/documents",
        params={"filename": "imdb-movies-2011.csv", "visibility": "private"},
        content=_csv(FILMS),
        headers={"X-Iakare-Principal": "bob"},
    )
    assert r.status_code == 201
    drain()
    ds = _save(client, sid, "golden", [_case("q", "Most votes in 2011?", contains=["Film 2"], docs=["imdb-movies-2011.csv"])])
    url = f"/api/v1/review/golden-sets/{ds['id']}/sources"
    alice = client.get(url, params={"caseId": "q"}, headers={"X-Iakare-Principal": "alice"}).json()
    assert alice["hidden"] == 1 and alice["documents"] == [] and alice["passages"] == [] and alice["missing"] == []
    bob = client.get(url, params={"caseId": "q"}, headers={"X-Iakare-Principal": "bob"}).json()
    assert bob["hidden"] == 0 and bob["passages"]


def test_an_unknown_dataset_is_not_found(rt):  # noqa: F811
    client, *_ = rt
    assert client.get("/api/v1/review/golden-sets/00000000-0000-0000-0000-000000000000").status_code == 404
