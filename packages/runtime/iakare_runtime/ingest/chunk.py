"""Recursive character chunker. Sizes are in approximate tokens (4 characters per token, ADR-0009).

Chunks never cross page boundaries, so every chunk cites exactly one page. Two behaviours, one per component version:
- `chunker.recursive@0.1.0` (recursive@1): the split as is; a heading can end up as a chunk of its own.
- `chunker.recursive@0.2.0` (recursive@2, ADR-0033 amendment): Markdown headings stay with the text that follows
  them: a heading block left at the end of a piece moves to the start of the next one, so no chunk is a heading
  alone. That chunk may exceed the size by the heading's length (at most a quarter of it).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass

from iakare_runtime.ingest.parse import Page

CHARS_PER_TOKEN = 4
SEPARATORS = ("\n\n", "\n", ". ", " ")
# Component version -> chunker behaviour. A version not listed here is refused (no silent fallback).
CHUNKER_VERSIONS = {"0.1.0": "recursive@1", "0.2.0": "recursive@2"}
_HEADING = re.compile(r"#{1,6}[ \t]+\S")  # a Markdown ATX heading line
_NS = uuid.UUID("8a7c1d2e-4b3f-5a6b-9c0d-1e2f3a4b5c6d")


@dataclass(frozen=True)
class Chunk:
    id: str
    ordinal: int
    page: int
    start: int  # character offset within the page text
    end: int
    text: str


def _split(text: str, limit: int, seps: tuple[str, ...]) -> list[str]:
    if len(text) <= limit:
        return [text]
    if not seps:
        return [text[i : i + limit] for i in range(0, len(text), limit)]
    sep, rest = seps[0], seps[1:]
    pieces = text.split(sep)
    out: list[str] = []
    buf = ""
    for piece in pieces:
        candidate = f"{buf}{sep}{piece}" if buf else piece
        if len(candidate) <= limit:
            buf = candidate
            continue
        if buf:
            out.append(buf)
        if len(piece) > limit:
            out.extend(_split(piece, limit, rest))
            buf = ""
        else:
            buf = piece
    if buf:
        out.append(buf)
    return out


def _trailing_heading(text: str, start: int, end: int) -> int | None:
    """Offset where a block of heading lines ends text[start:end] (blank lines allowed between them), else None."""
    lines = text[start:end].split("\n")
    offset = end
    found = None
    for line in reversed(lines):
        line_start = offset - len(line)
        if line.strip() and not _HEADING.match(line.strip()):
            break
        if line.strip():
            found = line_start
        offset = line_start - 1  # the newline before this line
    return found


def _keep_headings(text: str, spans: list[tuple[int, int]], limit: int) -> list[tuple[int, int]]:
    """Move a heading block that ends a span to the start of the next span (bounded by a quarter of the limit)."""
    out = list(spans)
    for i in range(len(out) - 1):
        start, end = out[i]
        h = _trailing_heading(text, start, end)
        if h is None or end - h > limit // 4 or out[i + 1][0] < end:
            continue
        out[i] = (start, h)
        out[i + 1] = (h, out[i + 1][1])
    return [(s, e) for s, e in out if text[s:e].strip()]


def chunk_pages(pages: list[Page], *, chunk_size: int, overlap: int, namespace: str, keep_headings: bool = False) -> list[Chunk]:
    """Deterministic chunks; IDs derive from namespace (document hash + config) and position. `keep_headings` is the
    recursive@2 behaviour (chunker.recursive@0.2.0); off, chunks are exactly those of recursive@1."""
    limit = max(64, chunk_size) * CHARS_PER_TOKEN
    tail = min(overlap, chunk_size // 2) * CHARS_PER_TOKEN
    chunks: list[Chunk] = []
    for page in pages:
        cursor = 0
        spans: list[tuple[int, int]] = []
        for piece in _split(page.text, limit, SEPARATORS):
            start = page.text.find(piece, cursor)
            start = cursor if start < 0 else start
            end = start + len(piece)
            cursor = end
            spans.append((start, end))
        for start, end in _keep_headings(page.text, spans, limit) if keep_headings else spans:
            prefix_start = max(0, start - tail) if chunks and chunks[-1].page == page.number else start
            text = page.text[prefix_start:end].strip()
            if not text:
                continue
            ordinal = len(chunks)
            cid = str(uuid.uuid5(_NS, f"{namespace}:{ordinal}:{page.number}:{prefix_start}:{end}"))
            chunks.append(Chunk(cid, ordinal, page.number, prefix_start, end, text))
    return chunks


def config_fingerprint(*parts: object) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]
