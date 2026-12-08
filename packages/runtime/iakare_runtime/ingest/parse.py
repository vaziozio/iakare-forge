"""PDF (text layer only) and UTF-8 text parsing. OCR is out of scope: scanned PDFs produce a diagnostic."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.ingest.sniff import PDF

PARSER_VERSION = "pdf-text@1"
# A page of running text has well over a thousand characters. Far fewer, on average, means the PDF is mostly images
# (design exports, scans with a stray text label): only that little text can ever be searched.
MIN_CHARS_PER_PAGE = 200
_WS = re.compile(r"[ \t\f\v]+")
_BLANKS = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class Page:
    number: int  # 1-based
    text: str


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(_WS.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


@dataclass(frozen=True)
class Parsed:
    pages: list[Page]  # pages with text only
    total_pages: int  # every page of the file, with or without text
    warning: str | None = None


def low_text_warning(pages: list[Page], total_pages: int) -> str | None:
    chars = sum(len(p.text) for p in pages)
    if total_pages == 0 or chars / total_pages >= MIN_CHARS_PER_PAGE:
        return None
    no_text = total_pages - len(pages)
    blank = f"; {no_text} of {total_pages} pages have no text at all" if no_text else ""
    return (
        f"Very little text could be extracted: {chars} characters from {total_pages} page{'s' if total_pages != 1 else ''}"
        f"{blank}. The document is probably mostly images; only that text can be searched (OCR is not supported)."
    )


def parse_document(data: bytes, mime: str, *, max_pages: int) -> Parsed:
    """Pages with text, the file's page count and, for PDFs, a warning when the text layer is nearly empty."""
    if mime != PDF:
        return Parsed(parse(data, mime, max_pages=max_pages), 1)
    pages = _pdf_pages(data, max_pages)
    total = len(pages)
    with_text = [p for p in pages if p.text]
    if not with_text:
        raise RuntimeFailure(ErrorCode.unsupported, "PDF has no extractable text (scanned images need OCR, which is not supported)")
    return Parsed(with_text, total, low_text_warning(with_text, total))


def parse(data: bytes, mime: str, *, max_pages: int) -> list[Page]:
    if mime != PDF:
        text = normalize(data.decode("utf-8"))
        if not text:
            raise RuntimeFailure(ErrorCode.invalid_input, "document has no text")
        return [Page(1, text)]
    return parse_document(data, mime, max_pages=max_pages).pages


def _pdf_pages(data: bytes, max_pages: int) -> list[Page]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise RuntimeFailure(ErrorCode.unsupported, "encrypted PDFs are not supported")
        if len(reader.pages) > max_pages:
            raise RuntimeFailure(ErrorCode.invalid_input, f"PDF has {len(reader.pages)} pages; limit is {max_pages}")
        return [Page(i + 1, normalize(p.extract_text() or "")) for i, p in enumerate(reader.pages)]
    except PyPdfError as exc:
        raise RuntimeFailure(ErrorCode.invalid_input, "PDF could not be read (corrupted or unsupported)") from exc
