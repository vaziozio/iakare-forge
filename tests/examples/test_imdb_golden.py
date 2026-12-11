"""The golden-set script of the IMDb example: labels come from the parser's own functions on the same file."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from tests.examples.test_imdb_parser import FILMS, _csv

SCRIPT = Path(__file__).resolve().parents[2] / "examples" / "imdb-parser" / "scripts" / "golden.py"


def _golden() -> ModuleType:
    spec = importlib.util.spec_from_file_location("imdb_golden", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_one_labelled_case_per_year_and_three_negatives(tmp_path):
    golden = _golden()
    (tmp_path / "imdb-movies-2011.csv").write_bytes(_csv(FILMS))
    (tmp_path / "imdb-movies-2012.csv").write_bytes(_csv([{**f, "release_date": "2012-05-01"} for f in FILMS]))
    cases = golden.build(tmp_path, 2011, 2012)
    assert [c["id"] for c in cases] == ["y2011-most_voted", "y2012-mean_rating", "neg-out-of-range", "neg-box-office", "neg-cast"]
    most_voted = cases[0]["turns"][0]["expect"]
    assert most_voted["answerContains"] == ["Film 2"] and most_voted["relevantDocuments"] == ["imdb-movies-2011.csv"]
    assert all(c["generatedBy"] and not c.get("reviewed") for c in cases)  # unreviewed until a person approves
    assert all("rubric" in c["turns"][0]["expect"] for c in cases[2:])


def test_a_file_of_another_year_is_refused(tmp_path):
    golden = _golden()
    (tmp_path / "imdb-movies-2012.csv").write_bytes(_csv(FILMS))  # films of 2011 under a 2012 name
    try:
        golden.build(tmp_path, 2012, 2012)
    except SystemExit as exc:
        assert "2011" in str(exc)
    else:
        raise AssertionError("a mislabelled file must be refused")
