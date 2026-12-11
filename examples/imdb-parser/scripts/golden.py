"""Golden set for the IMDb ratings example: one question per release year, labels by construction.

Each expected answer is computed with the same functions the parser service runs (`iakare_imdb_parser.report`), on
the same CSV the platform indexes, so a label is what the document says. The question type rotates over the years.
Three negative questions ask for what the documents do not hold and are judged against a rubric. Every case is
marked `generatedBy` and stays unreviewed until a person approves it (HITL actions, ADR-0034). Usage:
  python golden.py <data_dir> <first_year> <last_year> <out.jsonl>
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from iakare_imdb_parser.report import GENRE_MIN_FILMS, TOP_MIN_VOTES, Film, _fmt, read_films

GENERATOR = "script:imdb-golden@1 (labels from imdb-year@1)"
KINDS = ("top_rated", "most_voted", "mean_rating", "rated_8_plus", "best_genre")

NEGATIVES = [
    (
        "neg-out-of-range",
        "What was the highest rated film of 1995 on IMDb?",
        "The answer says the documents do not cover 1995 (or that it cannot find it) and does not name a 1995 film as the answer.",
    ),
    (
        "neg-box-office",
        "How much money did the most voted film of 2014 make at the worldwide box office?",
        "The answer may name the most voted 2014 film, but says the documents give no box-office figures instead of stating an amount.",
    ),
    (
        "neg-cast",
        "Which actor appeared in the most films released in 2019?",
        "The answer says the documents do not list actors or cast counts, and does not name an actor as the answer.",
    ),
]


def case(year: int, kind: str, question: str, answer: str, contains: list[str]) -> dict[str, Any]:
    return {
        "id": f"y{year}-{kind}",
        "tags": [f"year:{year}", kind],
        "generatedBy": GENERATOR,
        "turns": [
            {
                "user": question,
                "expect": {
                    "answerContains": contains,
                    "expectedAnswer": answer,
                    "relevantDocuments": [f"imdb-movies-{year}.csv"],
                    "retrievalK": 5,
                    "minCitations": 1,
                },
            }
        ],
    }


def for_year(year: int, films: list[Film]) -> dict[str, Any]:
    kind = KINDS[year % 5]
    rated = [f for f in films if f.rating is not None]
    if kind == "top_rated":
        top = sorted((f for f in rated if (f.votes or 0) >= TOP_MIN_VOTES), key=lambda f: (-(f.rating or 0), -(f.votes or 0), f.title))[0]
        q = (
            f"Which film released in {year} had the highest IMDb rating among films with at least {TOP_MIN_VOTES:,} votes, "
            "and what was its rating?"
        )
        return case(year, kind, q, f"{top.title} ({top.rating})", [top.title, str(top.rating)])
    if kind == "most_voted":
        top = sorted((f for f in rated if f.votes is not None), key=lambda f: (-(f.votes or 0), f.title))[0]
        return case(year, kind, f"Which {year} film received the most IMDb votes?", f"{top.title} ({top.votes_text} votes)", [top.title])
    if kind == "mean_rating":
        mean = _fmt(statistics.mean(f.rating or 0.0 for f in rated))
        return case(year, kind, f"What was the mean IMDb rating of the films released in {year}?", mean, [mean])
    if kind == "rated_8_plus":
        n = str(sum(1 for f in rated if (f.rating or 0) >= 8.0))
        return case(year, kind, f"How many films released in {year} were rated 8.0 or above on IMDb?", n, [n])
    by_genre: dict[str, list[float]] = defaultdict(list)
    for f in rated:
        for g in f.genres:
            by_genre[g].append(f.rating or 0.0)
    best = max(((g, statistics.mean(r)) for g, r in by_genre.items() if len(r) >= GENRE_MIN_FILMS), key=lambda x: x[1])
    q = f"Which genre had the highest mean IMDb rating in {year}, among genres with at least {GENRE_MIN_FILMS} rated films?"
    return case(year, kind, q, f"{best[0]} ({_fmt(best[1])})", [best[0]])


def build(data: Path, first: int, last: int) -> list[dict[str, Any]]:
    cases = []
    for year in range(first, last + 1):
        found, films = read_films((data / f"imdb-movies-{year}.csv").read_bytes())
        if found != year:
            raise SystemExit(f"imdb-movies-{year}.csv holds films of {found}")
        cases.append(for_year(year, films))
    for cid, question, rubric in NEGATIVES:
        cases.append(
            {"id": cid, "tags": ["negative"], "generatedBy": GENERATOR, "turns": [{"user": question, "expect": {"rubric": rubric}}]}
        )
    return cases


def main() -> None:
    data, first, last, out = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
    cases = build(data, first, last)
    out.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf-8")
    for c in cases:
        e = c["turns"][0]["expect"]
        print(f"{c['id']:<22} {e.get('expectedAnswer') or '(rubric)'}")


if __name__ == "__main__":
    main()
