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


def parse(data: bytes, mime: str, *, max_pages: int) -> list[Page]:
    if mime != PDF:
        text = normalize(data.decode("utf-8"))
        if not text:
            raise RuntimeFailure(ErrorCode.invalid_input, "document has no text")
        return [Page(1, text)]
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise RuntimeFailure(ErrorCode.unsupported, "encrypted PDFs are not supported")
        if len(reader.pages) > max_pages:
            raise RuntimeFailure(ErrorCode.invalid_input, f"PDF has {len(reader.pages)} pages; limit is {max_pages}")
        pages = [Page(i + 1, normalize(p.extract_text() or "")) for i, p in enumerate(reader.pages)]
    except PyPdfError as exc:
        raise RuntimeFailure(ErrorCode.invalid_input, "PDF could not be read (corrupted or unsupported)") from exc
    pages = [p for p in pages if p.text]
    if not pages:
        raise RuntimeFailure(ErrorCode.unsupported, "PDF has no extractable text (scanned images need OCR, which is not supported)")
    return pages
