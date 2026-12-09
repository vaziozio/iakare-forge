"""Wizard file profile and chunking rules (ADR-0031): local metadata, counts not values, fixed rules, stated limits."""

from __future__ import annotations

import json

import pytest

from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.ingest.profile import EXTRACT_CHARS, MAX_FILE_BYTES, FileShape, profile_file, suggest_chunking
from tests.runtime.pdfgen import make_pdf

FAQ = "\n".join(
    f"## How do I {verb}?\nYou can {verb} in the chat. The assistant shows the options and asks you to confirm.\n"
    for verb in ("book", "cancel", "change a time", "pay", "find you", "bring a friend")
)
TABLE = "| Service | Minutes |\n|---|---|\n| Manicure | 45 |\n| Pedicure | 60 |\n"
LONG_PT = "\n\n".join(
    " ".join(["A política de reembolso não se aplica aos casos em que o cliente já usou o serviço e para os quais"] * 40) for _ in range(4)
)


def shape(p):  # type: ignore[no-untyped-def]
    return FileShape.model_validate(p.model_dump(include={"kind", "units", "headings", "headingsMethod", "tables"}))


def test_markdown_faq_sections_headings_and_a_small_chunk():
    p = profile_file((FAQ + "\n" + TABLE).encode(), "faq.md", max_pages=10)
    assert (p.kind, p.units.unit, p.units.count, p.headings, p.headingsMethod) == ("markdown", "section", 6, 6, "markdown")
    assert (p.tables, p.tableRows, p.language.value) == (1, 2, "en")
    s = suggest_chunking([shape(p)])
    assert (s.chunkSize, s.overlap, s.measured, s.rules) == (256, 32, False, "chunking-rules@1")
    assert "short, self-contained" in s.reasons["chunkSize"]
    assert any("headings" in u for u in s.unsupported) and any("table rows" in u for u in s.unsupported)


def test_long_portuguese_paragraphs_get_a_larger_chunk_capped_by_a_local_embedder():
    p = profile_file(LONG_PT.encode(), "politica.txt", max_pages=10)
    assert (p.kind, p.units.unit, p.units.count, p.language.value, p.headingsMethod) == ("text", "paragraph", 4, "pt", "none")
    assert (suggest_chunking([shape(p)]).chunkSize, suggest_chunking([shape(p)]).overlap) == (768, 96)
    capped = suggest_chunking([shape(p)], embed_max_tokens=256)
    assert (capped.chunkSize, capped.overlap) == (204, 34) and "80% of the local embedding model" in capped.reasons["chunkSize"]
    assert p.extractTruncated and len(p.extract) == EXTRACT_CHARS


def test_csv_rows_and_pii_counted_never_returned_outside_the_extract():
    rows = "name,email,phone\n" + "".join(f"Client {i},client{i}@example.com,+55 11 90000-{1000 + i}\n" for i in range(5))
    p = profile_file((rows + "only,two\n").encode(), "clients.csv", max_pages=10)
    assert (p.kind, p.units.unit, p.units.count, p.columns, p.tables) == ("csv", "row", 6, 3, 1)
    assert p.piiSignals["email"] == 5 and p.piiSignals.get("phone", 0) >= 4  # the guardrail's own detectors
    assert any("different number of columns" in w for w in p.warnings) and any("personal data" in w for w in p.warnings)
    outside = json.dumps(p.model_dump(exclude={"extract"}))
    assert "example.com" not in outside and "90000" not in outside


def test_json_items_and_a_pdf_with_pages():
    items = [{"q": f"question {i}", "a": "answer " * 30} for i in range(8)]
    j = profile_file(json.dumps(items).encode(), "cases.json", max_pages=10)
    assert (j.kind, j.units.unit, j.units.count) == ("json", "item", 8)
    pages = make_pdf(["Refunds are processed within 5 business days.", "Returns are accepted for 30 days."])
    pdf = profile_file(pages, "p.pdf", max_pages=10)
    assert (pdf.kind, pdf.pages, pdf.pagesWithText) == ("pdf", 2, 2) and pdf.units.count >= 2


@pytest.mark.parametrize(
    ("data", "name", "message"),
    [
        (b"PK\x03\x04", "notes.docx", "only PDF"),
        (b"plain text", "fake.pdf", "does not match"),
        (b"%PDF-1.4 x", "real.txt", "does not match"),
        (b"\x00\x01", "data.csv", "binary"),
        (b"a" * (MAX_FILE_BYTES + 1), "big.txt", "larger than"),
        (b"{not json", "x.json", "JSON could not be read"),
    ],
)
def test_refused_files_say_why(data, name, message):
    with pytest.raises(RuntimeFailure) as exc:
        profile_file(data, name, max_pages=10)
    assert message in exc.value.message


def test_the_suggestion_weights_files_by_their_units():
    faq = shape(profile_file(FAQ.encode(), "faq.md", max_pages=10))  # 6 short sections
    long = shape(profile_file(LONG_PT.encode(), "p.txt", max_pages=10))  # 4 long paragraphs
    s = suggest_chunking([faq, long])
    assert s.chunkSize == 256 and "10 units" in s.basis
    with pytest.raises(RuntimeFailure):
        suggest_chunking([faq.model_copy(update={"units": faq.units.model_copy(update={"count": 0})})])
