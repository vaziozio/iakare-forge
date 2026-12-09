"""One release year of the IMDb dataset (one CSV file) as sections of text about its ratings.

Pure functions, no I/O. Every section starts with a heading that names the year, and every list line repeats it, so
that a chunk of any size still says which year it is about. Figures are computed from the file only; vote counts in
the source are rounded by IMDb's site ("25K", "1.1M") and are shown as such.
"""

from __future__ import annotations

import ast
import csv
import io
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass

PARSER = "imdb-year@1"
REQUIRED = ("id", "title", "rating", "votes", "release_date", "genres", "directors")
METASCORE_COLUMNS = ("méta_score", "meta_score", "metascore")
TOP_N = 10
TOP_MIN_VOTES = 10_000  # "highest rated" needs enough votes to mean something
GENRE_MIN_FILMS = 10
GENRE_BEST_MIN_VOTES = 1_000
MAX_GENRES_SHOWN = 4
GAP_MIN_VOTES = 5_000
BUCKETS = (
    (0.0, 5.0, "below 5.0"),
    (5.0, 6.0, "5.0 to 5.9"),
    (6.0, 7.0, "6.0 to 6.9"),
    (7.0, 8.0, "7.0 to 7.9"),
    (8.0, 10.1, "8.0 and above"),
)
_VOTES = re.compile(r"^(\d+(?:\.\d+)?)([KM]?)$")


class ReportError(ValueError):
    """The file cannot be read as one year of the dataset; the message is safe to show (no row content)."""


@dataclass(frozen=True)
class Film:
    title: str
    rating: float | None
    votes: int | None
    votes_text: str
    metascore: int | None
    genres: tuple[str, ...]
    director: str | None


@dataclass(frozen=True)
class Section:
    number: int
    text: str


def parse_votes(text: str) -> int | None:
    m = _VOTES.match(text.strip().upper())
    if not m:
        return None
    value = float(m.group(1)) * {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2)]
    return round(value)


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _names(text: str) -> tuple[str, ...]:
    """The source stores lists as Python literals ("['Drama', 'Musical']"); anything else counts as empty."""
    if not text.strip():
        return ()
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return ()
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(v.strip() for v in value if v.strip())
    return ()


def read_films(data: bytes) -> tuple[int, list[Film]]:
    """The release year of the file and its films. Raises ReportError when the file is not one year of the dataset."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ReportError("the file is not UTF-8") from exc
    reader = csv.DictReader(io.StringIO(text))
    header = reader.fieldnames or []
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise ReportError(f"missing columns: {', '.join(missing)}")
    meta_col = next((c for c in METASCORE_COLUMNS if c in header), None)
    films: list[Film] = []
    years: Counter[int] = Counter()
    for row in reader:
        date = (row.get("release_date") or "").strip()
        if len(date) >= 4 and date[:4].isdigit():
            years[int(date[:4])] += 1
        meta = _number(row.get(meta_col) or "") if meta_col else None
        directors = _names(row.get("directors") or "")
        votes_text = (row.get("votes") or "").strip()
        films.append(
            Film(
                title=(row.get("title") or "").strip() or "(untitled)",
                rating=_number(row.get("rating") or ""),
                votes=parse_votes(votes_text) if votes_text else None,
                votes_text=votes_text or "no votes",
                metascore=int(meta) if meta is not None else None,
                genres=_names(row.get("genres") or ""),
                director=directors[0] if directors else None,
            )
        )
    if not films:
        raise ReportError("the file has no rows")
    if len(years) != 1:
        found = ", ".join(str(y) for y in sorted(years)[:5]) or "none"
        raise ReportError(f"a file must hold one release year; found {len(years)} ({found})")
    return next(iter(years)), films


def _fmt(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _line(year: int, rank: int, f: Film) -> str:
    meta = f", Metascore {f.metascore}" if f.metascore is not None else ""
    genres = f", {' / '.join(f.genres[:MAX_GENRES_SHOWN])}" if f.genres else ""
    director = f", directed by {f.director}" if f.director else ""
    return f"- {year} #{rank}: {f.title} — IMDb rating {f.rating}, {f.votes_text} votes{meta}{genres}{director}."


def sections(year: int, films: list[Film]) -> list[Section]:
    rated = [f for f in films if f.rating is not None]
    ratings = [f.rating for f in rated if f.rating is not None]
    voted = [f for f in rated if f.votes is not None]
    out: list[str] = []

    # 1. Overview
    lines = [f"# IMDb ratings of {year}: overview", ""]
    lines.append(f"Films released in {year} in this dataset: {len(films)}; with an IMDb rating: {len(rated)}.")
    if ratings:
        lines.append(
            f"In {year} the mean IMDb rating was {_fmt(statistics.mean(ratings))} and the median {_fmt(statistics.median(ratings))} "
            f"(lowest {min(ratings)}, highest {max(ratings)})."
        )
        high = sum(1 for r in ratings if r >= 8.0)
        lines.append(f"In {year}, {high} films ({_fmt(100 * high / len(ratings))}%) were rated 8.0 or above.")
    metas = [f.metascore for f in films if f.metascore is not None]
    if metas:
        lines.append(f"In {year}, {len(metas)} films had a Metascore; their mean Metascore was {_fmt(statistics.mean(metas))}.")
    total_votes = sum(f.votes or 0 for f in films)
    lines.append(f"Total IMDb votes on {year} films: about {total_votes:,} (vote counts are rounded at the source).")
    out.append("\n".join(lines))

    # 2. Highest rated
    top = sorted((f for f in voted if (f.votes or 0) >= TOP_MIN_VOTES), key=lambda f: (-(f.rating or 0), -(f.votes or 0), f.title))
    lines = [f"# IMDb ratings of {year}: highest rated films (at least {TOP_MIN_VOTES:,} votes)", ""]
    lines += [_line(year, i, f) for i, f in enumerate(top[:TOP_N], 1)] or [f"- {year}: no film reached {TOP_MIN_VOTES:,} votes."]
    out.append("\n".join(lines))

    # 3. Most voted
    most = sorted(voted, key=lambda f: (-(f.votes or 0), f.title))
    lines = [f"# IMDb ratings of {year}: most voted films", ""]
    lines += [_line(year, i, f) for i, f in enumerate(most[:TOP_N], 1)]
    out.append("\n".join(lines))

    # 4. Genres
    by_genre: dict[str, list[Film]] = defaultdict(list)
    for f in rated:
        for g in f.genres:
            by_genre[g].append(f)
    lines = [f"# IMDb ratings of {year}: ratings by genre (genres with at least {GENRE_MIN_FILMS} rated films)", ""]
    genres = sorted(
        ((g, fs) for g, fs in by_genre.items() if len(fs) >= GENRE_MIN_FILMS),
        key=lambda item: -statistics.mean(f.rating or 0 for f in item[1]),
    )
    for g, fs in genres:
        known = [f for f in fs if (f.votes or 0) >= GENRE_BEST_MIN_VOTES]
        best = max(known, key=lambda f: (f.rating or 0, f.votes or 0, f.title)) if known else None
        best_text = (
            f"; best rated with at least {GENRE_BEST_MIN_VOTES:,} votes: {best.title} ({best.rating}, {best.votes_text} votes)"
            if best
            else ""
        )
        lines.append(f"- {year} {g}: {len(fs)} rated films, mean rating {_fmt(statistics.mean(f.rating or 0 for f in fs))}{best_text}.")
    if not genres:
        lines.append(f"- {year}: no genre has {GENRE_MIN_FILMS} rated films.")
    out.append("\n".join(lines))

    # 5. Distribution
    lines = [f"# IMDb ratings of {year}: rating distribution", ""]
    for lower, upper, label in BUCKETS:
        n = sum(1 for r in ratings if lower <= r < upper)
        share = f" ({_fmt(100 * n / len(ratings))}%)" if ratings else ""
        lines.append(f"- {year}, rating {label}: {n} films{share}.")
    out.append("\n".join(lines))

    # 6. Critics and audiences
    both = [f for f in voted if f.metascore is not None and (f.votes or 0) >= GAP_MIN_VOTES]
    lines = [f"# IMDb ratings of {year}: critics (Metascore) and audiences (IMDb rating)", ""]
    if both:
        lines.append(
            f"In {year}, {len(both)} films with at least {GAP_MIN_VOTES:,} votes had a Metascore: mean IMDb rating "
            f"{_fmt(statistics.mean(f.rating or 0 for f in both))} (out of 10), mean Metascore "
            f"{_fmt(statistics.mean(f.metascore or 0 for f in both))} (out of 100)."
        )

        def gap(f: Film) -> float:
            return (f.rating or 0) * 10 - (f.metascore or 0)

        lines.append(f"Films audiences liked more than critics in {year} (IMDb rating times 10 minus Metascore):")
        lines += [_line(year, i, f) for i, f in enumerate(sorted(both, key=lambda f: (-gap(f), f.title))[:3], 1)]
        lines.append(f"Films critics liked more than audiences in {year}:")
        lines += [_line(year, i, f) for i, f in enumerate(sorted(both, key=lambda f: (gap(f), f.title))[:3], 1)]
    else:
        lines.append(f"- {year}: no film has both a Metascore and {GAP_MIN_VOTES:,} votes.")
    out.append("\n".join(lines))
    return [Section(i, text) for i, text in enumerate(out, 1)]


def report(data: bytes) -> list[Section]:
    year, films = read_films(data)
    return sections(year, films)
