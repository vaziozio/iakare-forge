"""Content sniffing: the declared MIME type is never trusted (quarantine step, spec 11)."""

from __future__ import annotations

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure

PDF = "application/pdf"
TEXT = "text/plain"
MARKDOWN = "text/markdown"
CSV = "text/csv"  # UTF-8 text named *.csv; read only by a parser service (ADR-0033)


def sniff(data: bytes, filename: str, allowed: frozenset[str]) -> str:
    """Return the detected MIME type or raise invalid_input."""
    if not data:
        raise RuntimeFailure(ErrorCode.invalid_input, "empty file")
    if data[:5] == b"%PDF-":
        mime = PDF
    else:
        if b"\x00" in data:
            raise RuntimeFailure(ErrorCode.invalid_input, "binary file: only PDF and UTF-8 text are supported")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RuntimeFailure(ErrorCode.invalid_input, "text file is not valid UTF-8") from exc
        lower = filename.lower()
        mime = MARKDOWN if lower.endswith((".md", ".markdown")) else CSV if lower.endswith(".csv") else TEXT
    if mime not in allowed:
        raise RuntimeFailure(ErrorCode.invalid_input, f"file type {mime} is not allowed by this upload source")
    return mime
