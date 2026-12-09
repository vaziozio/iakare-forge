"""The example parser service (ADR-0033) on a small TEST-ONLY file of fictional films in the dataset's layout."""

from __future__ import annotations

import csv
import io
from typing import Any

from starlette.testclient import TestClient

from iakare_imdb_parser.app import create_app
from iakare_imdb_parser.report import PARSER, ReportError, parse_votes, report

COLUMNS = ["id", "title", "rating", "votes", "méta_score", "release_date", "genres", "directors"]


def _csv(rows: list[dict[str, Any]], columns: list[str] = COLUMNS) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, quoting=csv.QUOTE_ALL)
    writer.writeheader()
    for r in rows:
        writer.writerow({c: r.get(c, "") for c in columns})
    return out.getvalue().encode("utf-8")


def _film(i: int, rating: float, votes: str, *, year: int = 2011, meta: int | None = None, genres: str = "['Drama']") -> dict[str, Any]:
    return {
        "id": f"tt{i:07d}",
        "title": f"Film {i}",
        "rating": rating,
        "votes": votes,
        "méta_score": "" if meta is None else meta,
        "release_date": f"{year}-05-0{1 + i % 9}",
        "genres": genres,
        "directors": f"['Director {i}']",
    }


FILMS = [
    _film(1, 9.1, "900"),  # best rating, too few votes for the "highest rated" list
    _film(2, 8.4, "1.2M", meta=90, genres="['Sci-Fi', 'Drama']"),
    _film(3, 8.4, "250K", meta=40),
    _film(4, 7.0, "12K", meta=85),
    _film(5, 4.5, "30K", meta=20),
    *[_film(10 + i, 6.0, "11K") for i in range(10)],
]


def test_votes_are_read_as_the_source_rounds_them():
    assert parse_votes("25K") == 25_000 and parse_votes("1.2M") == 1_200_000 and parse_votes("301") == 301
    assert parse_votes("n/a") is None


def test_one_year_becomes_six_sections_and_every_line_names_the_year():
    sections = report(_csv(FILMS))
    assert [s.number for s in sections] == [1, 2, 3, 4, 5, 6]
    overview, top, most = sections[0].text, sections[1].text, sections[2].text
    assert overview.startswith("# IMDb ratings of 2011: overview") and "Films released in 2011 in this dataset: 15" in overview
    # Highest rated needs 10,000 votes: Film 1 (9.1, 900 votes) is left out; ties go to the film with more votes.
    lines = [line for line in top.splitlines() if line.startswith("- ")]
    assert lines[0].startswith("- 2011 #1: Film 2 — IMDb rating 8.4, 1.2M votes, Metascore 90")
    assert lines[1].startswith("- 2011 #2: Film 3") and "Film 1 " not in top
    assert most.splitlines()[2].startswith("- 2011 #1: Film 2")
    for s in sections:
        assert s.text.startswith("# IMDb ratings of 2011")
        assert all("2011" in line for line in s.text.splitlines() if line.startswith("- "))


def test_files_that_are_not_one_year_of_the_dataset_are_refused():
    for data, message in [
        (_csv([_film(1, 7.0, "1K"), _film(2, 7.0, "1K", year=2012)]), "one release year"),
        (_csv([_film(1, 7.0, "1K")], columns=["id", "title"]), "missing columns"),
        (_csv([]), "no rows"),
        (b"\xff\xfe", "not UTF-8"),
    ]:
        try:
            report(data)
        except ReportError as exc:
            assert message in str(exc)
        else:
            raise AssertionError(message)


def test_the_service_speaks_the_contract_and_checks_its_inputs():
    client = TestClient(create_app(token="t0ken-for-tests"))
    assert client.get("/health").json() == {"status": "ok", "parser": PARSER}
    auth = {"Authorization": "Bearer t0ken-for-tests", "Content-Type": "text/csv", "X-Iakare-Filename": "imdb-movies-2011.csv"}
    ok = client.post("/parse", content=_csv(FILMS), headers=auth)
    assert ok.status_code == 200
    body = ok.json()
    assert body["parser"] == PARSER and body["warning"] is None and [p["number"] for p in body["pages"]] == [1, 2, 3, 4, 5, 6]
    assert client.post("/parse", content=_csv(FILMS), headers={**auth, "Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/parse", content=b"%PDF-1.7", headers={**auth, "Content-Type": "application/pdf"}).status_code == 415
    bad = client.post("/parse", content=_csv([_film(1, 7.0, "1K"), _film(2, 7.0, "1K", year=2012)]), headers=auth)
    assert bad.status_code == 422 and "one release year" in bad.json()["detail"]
