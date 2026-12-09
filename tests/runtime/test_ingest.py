from __future__ import annotations

import pytest

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.ingest.chunk import CHARS_PER_TOKEN, chunk_pages
from iakare_runtime.ingest.parse import MIN_CHARS_PER_PAGE, Page, parse, parse_document
from iakare_runtime.ingest.sniff import MARKDOWN, PDF, TEXT, sniff
from tests.runtime.pdfgen import make_pdf

ALL = frozenset({PDF, TEXT, MARKDOWN})


def test_sniff_ignores_declared_name_for_pdf_and_rejects_binary():
    assert sniff(make_pdf(["hello"]), "notes.txt", ALL) == PDF
    assert sniff(b"# Title\n", "readme.md", ALL) == MARKDOWN
    assert sniff(b"plain", "a.txt", ALL) == TEXT
    for data in (b"", b"\x00\x01binary", b"\xff\xfe\xfa"):
        with pytest.raises(RuntimeFailure) as exc:
            sniff(data, "x.txt", ALL)
        assert exc.value.code == ErrorCode.invalid_input
    with pytest.raises(RuntimeFailure, match="not allowed"):
        sniff(b"text", "a.txt", frozenset({PDF}))


def test_parse_pdf_pages_and_text():
    pages = parse(make_pdf(["Refunds take 5 days.", "Shipping is free over 50 euros."]), PDF, max_pages=10)
    assert [p.number for p in pages] == [1, 2]
    assert "Refunds take 5 days" in pages[0].text
    assert "Shipping" in pages[1].text


def test_parse_limits_and_unsupported():
    with pytest.raises(RuntimeFailure, match="limit is 1"):
        parse(make_pdf(["a", "b"]), PDF, max_pages=1)
    with pytest.raises(RuntimeFailure) as exc:
        parse(make_pdf(["", ""]), PDF, max_pages=10)
    assert exc.value.code == ErrorCode.unsupported and "OCR" in exc.value.message
    with pytest.raises(RuntimeFailure, match="could not be read"):
        parse(b"%PDF-1.4\ngarbage", PDF, max_pages=10)


def test_parse_document_counts_every_page_and_warns_on_little_text():
    sparse = parse_document(make_pdf(["Offboarding guide", "", ""]), PDF, max_pages=10)
    assert sparse.total_pages == 3 and [p.number for p in sparse.pages] == [1]
    assert sparse.warning is not None and "17 characters from 3 pages" in sparse.warning and "2 of 3 pages have no text" in sparse.warning
    full = parse_document(make_pdf(["x" * MIN_CHARS_PER_PAGE, "y" * MIN_CHARS_PER_PAGE]), PDF, max_pages=10)
    assert full.total_pages == 2 and full.warning is None
    short_text = parse_document(b"Short note.", TEXT, max_pages=10)
    assert short_text.total_pages == 1 and short_text.warning is None  # plain text is all text: never a warning


def test_parse_text_is_one_page():
    pages = parse(b"line one\r\nline two", TEXT, max_pages=10)
    assert len(pages) == 1 and pages[0].number == 1


def test_a_heading_stays_with_the_text_after_it_since_0_2_0():
    # Seen live (IMDb case): a section longer than a chunk left its heading as a chunk of its own, which retrieval
    # ranked first and which carried no data. recursive@2 (chunker.recursive@0.2.0) moves the heading to the next
    # piece; recursive@1 (0.1.0, the default) is left exactly as it was.
    body = "\n".join(f"- 2014 Genre {i}: 10 rated films, mean rating 7.{i}." for i in range(60))
    text = f"Intro line.\n\n# Ratings of 2014: by genre\n\n{body}\n\n## Notes\n\nShort closing note."
    pages = [Page(1, text)]

    def alone(chunks):
        return [c for c in chunks if all(line.startswith("#") for line in c.text.splitlines() if line.strip())]

    # recursive@1: the heading ends the intro's chunk, apart from its data.
    old = chunk_pages(pages, chunk_size=128, overlap=0, namespace="doc")
    head = next(c for c in old if "# Ratings of 2014: by genre" in c.text)
    assert head.text.endswith("# Ratings of 2014: by genre") and "- 2014 Genre 0:" not in head.text
    chunks = chunk_pages(pages, chunk_size=128, overlap=0, namespace="doc", keep_headings=True)
    assert len(chunks) > 2 and not alone(chunks)
    genre = next(c for c in chunks if "# Ratings of 2014: by genre" in c.text)
    assert genre.text.startswith("# Ratings of 2014: by genre") and "- 2014 Genre 0:" in genre.text
    assert next(c for c in chunks if "## Notes" in c.text).text.endswith("Short closing note.")
    assert all(text[c.start : c.end].strip() == c.text for c in chunks)


def test_a_long_heading_block_is_not_moved():
    headings = "\n".join(f"# Heading {i} " + "x" * 40 for i in range(12))  # more than a quarter of the limit
    text = f"{'Lead sentence. ' * 30}\n\n{headings}\n\n{'Body sentence. ' * 40}"
    chunks = chunk_pages([Page(1, text)], chunk_size=128, overlap=0, namespace="doc", keep_headings=True)
    limit = 128 * CHARS_PER_TOKEN
    assert all(len(c.text) <= limit for c in chunks)


def test_chunks_are_deterministic_bounded_and_page_local():
    text = " ".join(f"Sentence number {i} about policy." for i in range(400))
    pages = [Page(1, text), Page(2, "Short page.")]
    a = chunk_pages(pages, chunk_size=64, overlap=8, namespace="doc-1")
    b = chunk_pages(pages, chunk_size=64, overlap=8, namespace="doc-1")
    assert [c.id for c in a] == [c.id for c in b]
    assert len({c.id for c in a}) == len(a)
    limit = (64 + 8) * CHARS_PER_TOKEN
    assert all(len(c.text) <= limit for c in a)
    assert a[-1].page == 2 and a[-1].text == "Short page."
    assert all(pages[c.page - 1].text[c.start : c.end].strip() == c.text for c in a)
    assert {c.id for c in chunk_pages(pages, chunk_size=64, overlap=8, namespace="doc-2")}.isdisjoint({c.id for c in a})
    # Text without Markdown headings chunks the same in both versions.
    assert chunk_pages(pages, chunk_size=64, overlap=8, namespace="doc-1", keep_headings=True) == a
