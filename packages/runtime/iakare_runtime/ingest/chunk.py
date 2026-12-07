"""Recursive character chunker. Sizes are in approximate tokens (4 characters per token, ADR-0009).

Chunks never cross page boundaries, so every chunk cites exactly one page.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from iakare_runtime.ingest.parse import Page

CHARS_PER_TOKEN = 4
SEPARATORS = ("\n\n", "\n", ". ", " ")
CHUNKER_VERSION = "recursive@1"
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


def chunk_pages(pages: list[Page], *, chunk_size: int, overlap: int, namespace: str) -> list[Chunk]:
    """Deterministic chunks; IDs derive from namespace (document hash + config) and position."""
    limit = max(64, chunk_size) * CHARS_PER_TOKEN
    tail = min(overlap, chunk_size // 2) * CHARS_PER_TOKEN
    chunks: list[Chunk] = []
    for page in pages:
        cursor = 0
        for piece in _split(page.text, limit, SEPARATORS):
            start = page.text.find(piece, cursor)
            start = cursor if start < 0 else start
            end = start + len(piece)
            cursor = end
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
