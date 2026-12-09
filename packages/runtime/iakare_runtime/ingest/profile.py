"""Local profile of a file given to the wizard, and the rule-based chunking suggestion (ADR-0031).

Everything here runs in this process on the bytes it is given: nothing is stored, logged or sent anywhere. The profile
is metadata (counts and lengths); PII is counted, never returned. The `extract` is the file's own text, cut at the
description limit, for the browser that sent it.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.guardrails import injection_signals, redact_pii
from iakare_runtime.ingest.chunk import CHARS_PER_TOKEN
from iakare_runtime.ingest.parse import normalize, parse_document
from iakare_runtime.ingest.sniff import CSV, MARKDOWN, PDF, TEXT, sniff

PROFILE_VERSION = "file-profile@1"
RULES_VERSION = "chunking-rules@1"
MAX_FILE_BYTES = 10_000_000
EXTRACT_CHARS = 4000  # the description limit (assist.MAX_DESCRIPTION_CHARS)
SCAN_CHARS = 2_000_000  # PII, injection and language scans look at this much text at most
EXTENSIONS = {".pdf": "pdf", ".txt": "text", ".md": "markdown", ".markdown": "markdown", ".csv": "csv", ".json": "json"}
SHORT_UNIT_TOKENS = 150
LONG_UNIT_TOKENS = 600
TEMPLATE_CHUNKING = (512, 64)

Kind = Literal["pdf", "text", "markdown", "csv", "json"]
Unit = Literal["paragraph", "section", "row", "item"]

_MD_HEADING = re.compile(r"^#{1,6}\s+\S")
_MD_TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")
_PARAGRAPHS = re.compile(r"\n\s*\n")
_WORDS = re.compile(r"[a-záàâãéêíóôõúüçñ]+")
_STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        [
            "the",
            "and",
            "of",
            "to",
            "in",
            "is",
            "that",
            "for",
            "it",
            "with",
            "as",
            "on",
            "are",
            "be",
            "this",
            "by",
            "not",
            "or",
            "you",
            "your",
            "from",
        ]
    ),
    "pt": frozenset(
        [
            "de",
            "que",
            "não",
            "para",
            "com",
            "uma",
            "os",
            "no",
            "se",
            "na",
            "por",
            "mais",
            "as",
            "dos",
            "como",
            "mas",
            "ao",
            "das",
            "você",
            "seu",
            "sua",
        ]
    ),
    "es": frozenset(
        ["el", "los", "del", "las", "por", "una", "con", "para", "es", "lo", "como", "más", "pero", "sus", "le", "ya", "usted", "su", "al"]
    ),
}


class UnitStats(BaseModel):
    unit: Unit
    count: int = Field(ge=0)
    medianTokens: int = Field(ge=0)
    p90Tokens: int = Field(ge=0)
    maxTokens: int = Field(ge=0)


class Language(BaseModel):
    value: str  # en, pt, es or unknown
    method: str = "common words in English, Portuguese and Spanish (a guess)"


class FileProfile(BaseModel):
    version: str = PROFILE_VERSION
    filename: str
    kind: Kind
    bytes: int
    pages: int
    pagesWithText: int
    characters: int
    approxTokens: int
    units: UnitStats
    headings: int
    headingsMethod: Literal["markdown", "heuristic", "none"]
    tables: int
    tableRows: int
    columns: int | None = None
    language: Language
    piiSignals: dict[str, int]  # counts per kind (pattern-based); the values are never returned
    promptInjectionSignals: list[str]
    warnings: list[str]
    extract: str
    extractTruncated: bool


class FileShape(BaseModel):
    """What the chunking rules read from a profile (the studio sends these back for the files it kept)."""

    model_config = ConfigDict(extra="forbid")  # the shape only: never the extract
    kind: Kind
    units: UnitStats
    headings: int = Field(ge=0)
    headingsMethod: Literal["markdown", "heuristic", "none"]
    tables: int = Field(ge=0)


class ChunkingSuggestion(BaseModel):
    rules: str = RULES_VERSION
    chunkSize: int
    overlap: int
    basis: str
    reasons: dict[str, str]  # setting -> why
    unsupported: list[str]
    measured: bool = False  # never: the rules do not measure retrieval (use a labelled dataset, ADR-0029)


def tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def _stats(unit: Unit, lengths: list[int]) -> UnitStats:
    if not lengths:
        return UnitStats(unit=unit, count=0, medianTokens=0, p90Tokens=0, maxTokens=0)
    s = sorted(lengths)
    return UnitStats(
        unit=unit, count=len(s), medianTokens=s[(len(s) - 1) // 2], p90Tokens=s[min(len(s) - 1, int(len(s) * 0.9))], maxTokens=s[-1]
    )


def _language(text: str) -> Language:
    words = _WORDS.findall(text[:SCAN_CHARS].lower())
    counts = {lang: sum(1 for w in words if w in stop) for lang, stop in _STOPWORDS.items()}
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    (best, n), (_, second) = ranked[0], ranked[1]
    return Language(value=best if n >= 5 and n >= 1.5 * second else "unknown")


def _heading_like(lines: list[str], i: int) -> bool:
    """A short line without closing punctuation, after a blank line (or first), followed by text. A heuristic."""
    line = lines[i].strip()
    if not 3 <= len(line) <= 80 or line[-1] in ".,;:?!)" or line.startswith(("-", "*", "|", "•")):
        return False
    before = i == 0 or not lines[i - 1].strip()
    after = i + 1 < len(lines) and bool(lines[i + 1].strip())
    return before and after and any(c.isalpha() for c in line)


def _markdown_tables(lines: list[str]) -> tuple[int, int]:
    tables = rows = 0
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|") and i + 1 < len(lines) and _MD_TABLE_SEP.match(lines[i + 1].strip()):
            tables += 1
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            rows += j - i - 2
            i = j
        else:
            i += 1
    return tables, rows


def _text_structure(text: str, kind: Kind) -> tuple[UnitStats, int, Literal["markdown", "heuristic", "none"], int, int]:
    lines = text.split("\n")
    tables, table_rows = _markdown_tables(lines)
    md = [i for i, line in enumerate(lines) if _MD_HEADING.match(line)] if kind == "markdown" else []
    if md:
        bounds = [*md, len(lines)]
        sections = ["\n".join(lines[a:b]).strip() for a, b in itertools.pairwise(bounds)]
        head = "\n".join(lines[: md[0]]).strip()
        units = [s for s in ([head] if head else []) + sections if s]
        return _stats("section", [tokens(u) for u in units]), len(md), "markdown", tables, table_rows
    heuristic = sum(1 for i in range(len(lines)) if _heading_like(lines, i))
    paragraphs = [p.strip() for p in _PARAGRAPHS.split(text) if p.strip()]
    method: Literal["markdown", "heuristic", "none"] = "heuristic" if heuristic else "none"
    return _stats("paragraph", [tokens(p) for p in paragraphs]), heuristic, method, tables, table_rows


def profile_file(data: bytes, filename: str, *, max_pages: int) -> FileProfile:
    """Profile one file. Raises RuntimeFailure (invalid_input or unsupported) with a message for the user."""
    if len(data) > MAX_FILE_BYTES:
        raise RuntimeFailure(ErrorCode.invalid_input, f"file is larger than {MAX_FILE_BYTES // 1_000_000} MB")
    name = filename.strip().replace("\\", "/").rsplit("/", 1)[-1][:200] or "file"
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if ext not in EXTENSIONS:
        raise RuntimeFailure(ErrorCode.unsupported, "only PDF, .txt, .md, .csv and .json files are accepted")
    mime = sniff(data, name, frozenset({PDF, TEXT, MARKDOWN, CSV}))
    if (ext == ".pdf") != (mime == PDF):
        raise RuntimeFailure(ErrorCode.invalid_input, f"the content does not match the {ext} extension")
    kind: Kind = EXTENSIONS[ext]  # type: ignore[assignment]
    warnings: list[str] = []
    columns: int | None = None
    if kind == "pdf":
        parsed = parse_document(data, PDF, max_pages=max_pages)
        pages, with_text = parsed.total_pages, len(parsed.pages)
        text = "\n\n".join(p.text for p in parsed.pages)
        if parsed.warning:
            warnings.append(parsed.warning)
        units, headings, method, tables, table_rows = _text_structure(text, kind)
        extract_source = text
    else:
        raw = data.decode("utf-8").lstrip("﻿")
        pages, with_text = 1, 1
        text = normalize(raw)
        extract_source = raw
        if not text:
            raise RuntimeFailure(ErrorCode.invalid_input, "the file has no text")
        if kind == "csv":
            units, columns, ragged = _csv_rows(raw)
            headings, method, tables, table_rows = 0, "none", 1, units.count
            if ragged:
                warnings.append(f"{ragged} row(s) have a different number of columns than the header")
        elif kind == "json":
            units = _json_items(raw)
            headings, method, tables, table_rows = 0, "none", 0, 0
        else:
            units, headings, method, tables, table_rows = _text_structure(text, kind)
    _, pii = redact_pii(text[:SCAN_CHARS])
    if pii:
        warnings.append("Patterns that look like personal data were found (counts only). Choose the data sensitivity accordingly.")
    return FileProfile(
        filename=name,
        kind=kind,
        bytes=len(data),
        pages=pages,
        pagesWithText=with_text,
        characters=len(text),
        approxTokens=tokens(text),
        units=units,
        headings=headings,
        headingsMethod=method,
        tables=tables,
        tableRows=table_rows,
        columns=columns,
        language=_language(text),
        piiSignals=pii,
        promptInjectionSignals=list(injection_signals(text[:SCAN_CHARS])),
        warnings=warnings,
        extract=extract_source[:EXTRACT_CHARS],
        extractTruncated=len(extract_source) > EXTRACT_CHARS,
    )


def _csv_rows(raw: str) -> tuple[UnitStats, int, int]:
    try:
        rows = [r for r in csv.reader(io.StringIO(raw)) if any(c.strip() for c in r)]
    except csv.Error as exc:
        raise RuntimeFailure(ErrorCode.invalid_input, f"CSV could not be read: {exc}") from exc
    if not rows:
        raise RuntimeFailure(ErrorCode.invalid_input, "the CSV has no rows")
    header, body = rows[0], rows[1:]
    ragged = sum(1 for r in body if len(r) != len(header))
    return _stats("row", [tokens(", ".join(r)) for r in body]), len(header), ragged


def _json_items(raw: str) -> UnitStats:
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise RuntimeFailure(ErrorCode.invalid_input, f"JSON could not be read: {exc}") from exc
    items = value if isinstance(value, list) else list(value.values()) if isinstance(value, dict) else [value]
    return _stats("item", [tokens(json.dumps(i, ensure_ascii=False)) for i in items])


def suggest_chunking(files: list[FileShape], *, embed_max_tokens: int | None = None) -> ChunkingSuggestion:
    """chunkSize and overlap from the files' unit lengths, by fixed rules; what the chunker cannot do is listed."""
    measured = [f for f in files if f.units.count]
    if not measured:
        raise RuntimeFailure(ErrorCode.invalid_input, "no text units in the files")
    # Median of the files' unit medians, weighted by how many units each file has.
    weighted = sorted((f.units.medianTokens, f.units.count) for f in measured)
    half, seen, median = sum(c for _, c in weighted) / 2, 0, weighted[-1][0]
    for value, count in weighted:
        seen += count
        if seen >= half:
            median = value
            break
    units = sorted({f.units.unit for f in measured})
    total = sum(f.units.count for f in measured)
    basis = f"median length of {total} units ({', '.join(units)}): about {median} tokens"
    if median <= SHORT_UNIT_TOKENS:
        size, overlap = 256, 32
        why = f"short, self-contained units (median {median} tokens, at most {SHORT_UNIT_TOKENS}): smaller chunks keep about one unit each"
    elif median > LONG_UNIT_TOKENS:
        size, overlap = 768, 96
        why = f"long continuous units (median {median} tokens, over {LONG_UNIT_TOKENS}): larger chunks keep more of each in one piece"
    else:
        size, overlap = TEMPLATE_CHUNKING
        why = f"units of medium length (median {median} tokens): the template's size fits them"
    reasons = {"chunkSize": why, "overlap": f"{overlap} tokens, an eighth of the chunk, so a sentence cut at a border appears in both"}
    if embed_max_tokens:
        cap = max(64, int(embed_max_tokens * 0.8))
        if size > cap:
            size, overlap = cap, min(overlap, cap // 6)
            reasons["chunkSize"] += f"; capped at {cap}, 80% of the local embedding model's {embed_max_tokens}-token window"
            reasons["overlap"] = f"{overlap} tokens, kept under a sixth of the capped chunk"
    unsupported = []
    if any(f.headings for f in measured):
        unsupported.append(
            "Splitting at headings: chunker.recursive does not. It splits at blank lines first, so a section separated"
            " by blank lines stays whole when it fits in a chunk; since version 0.2.0 a Markdown heading stays with the"
            " text after it."
        )
    if any(f.tables or f.kind == "csv" for f in measured):
        unsupported.append(
            "Keeping table rows with their header: not supported. A row stays whole when it is shorter than a chunk;"
            " the header is not repeated in each chunk."
        )
    return ChunkingSuggestion(chunkSize=size, overlap=overlap, basis=basis, reasons=reasons, unsupported=unsupported)
