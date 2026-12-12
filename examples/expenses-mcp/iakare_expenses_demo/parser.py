"""Parser service of the expenses example (contract parse@1, ADR-0033): ``POST /parse``.

- ``text/csv`` in the layout of the limits table (``categoria,unidade,cidade,cargo,limite_brl``) becomes one page per
  category and city, each line naming the category, the city, the role and the unit. A chunk taken from any page then
  still says which limit it is, which a raw CSV row split by a chunker would not.
- ``text/plain`` (policies, FAQ, receipts) passes through as one page; a form feed starts a new page.

Other types get 415, other CSV layouts 422, bodies over 2 MB 413. Logs carry sizes and timing only, never content.
An optional bearer token (``IAKARE_PARSER_TOKEN``) protects ``/parse``.
"""

from __future__ import annotations

import csv
import hmac
import io
import logging
import os
import time
from collections import OrderedDict
from urllib.parse import unquote

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

PARSER = "expenses@1"
MAX_BYTES = 2_000_000
HEADER = ["categoria", "unidade", "cidade", "cargo", "limite_brl"]
log = logging.getLogger("iakare.expenses_parser")


class ParseError(ValueError):
    pass


def _brl(value: float) -> str:
    return f"R$ {value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def limits_pages(body: bytes) -> list[str]:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("the CSV must be UTF-8") from exc
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or [c.strip().lower() for c in rows[0]] != HEADER:
        raise ParseError(f"expected the limits table with the header {','.join(HEADER)}")
    groups: OrderedDict[tuple[str, str, str], list[tuple[str, float]]] = OrderedDict()
    for n, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        if len(row) != len(HEADER):
            raise ParseError(f"line {n}: expected {len(HEADER)} columns")
        category, unit, city, role, raw = (c.strip() for c in row)
        try:
            value = float(raw)
        except ValueError as exc:
            raise ParseError(f"line {n}: limite_brl is not a number") from exc
        groups.setdefault((category, city, unit), []).append((role, value))
    if not groups:
        raise ParseError("the table has no rows")
    listed = sorted({city for (_, city, _) in groups if city.casefold() != "demais cidades"})
    pages = []
    for (category, city, unit), limits in groups.items():
        lines = [f"Tabela de limites de reembolso (regra R4): {category} em {city}, {unit}."]
        if city.casefold() == "demais cidades":
            # The table names a few capitals; say plainly that every other city uses this row.
            lines.append(
                f"Vale para qualquer cidade fora de {', '.join(listed)} (por exemplo Curitiba, Porto Alegre, Salvador, Belo Horizonte)."
            )
        lines += [f"- {category} em {city} para o cargo {role}: limite de {_brl(v)} {unit}." for role, v in limits]
        pages.append("\n".join(lines))
    return pages


def text_pages(body: bytes) -> list[str]:
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("the text must be UTF-8") from exc
    pages = [p.strip() for p in text.split("\f")]
    pages = [p for p in pages if p]
    if not pages:
        raise ParseError("the document is empty")
    return pages


def _problem(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


def create_app(token: str | None = None) -> Starlette:
    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "parser": PARSER})

    async def parse(request: Request) -> JSONResponse:
        if token is not None:
            given = request.headers.get("authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return _problem(401, "missing or wrong bearer token")
        mime = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if mime not in ("text/csv", "text/plain"):
            return _problem(415, "this service reads text/csv (the limits table) and text/plain")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BYTES:
            return _problem(413, f"at most {MAX_BYTES} bytes")
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > MAX_BYTES:
                return _problem(413, f"at most {MAX_BYTES} bytes")
        name = unquote(request.headers.get("x-iakare-filename", ""))[:200]
        started = time.monotonic()
        try:
            pages = limits_pages(bytes(body)) if mime == "text/csv" else text_pages(bytes(body))
        except ParseError as exc:
            log.info("rejected bytes=%d reason=%s", len(body), exc)
            return _problem(422, str(exc))
        log.info("parsed file=%s type=%s bytes=%d pages=%d ms=%d", name, mime, len(body), len(pages), (time.monotonic() - started) * 1000)
        return JSONResponse({"parser": PARSER, "pages": [{"number": i, "text": t} for i, t in enumerate(pages, 1)], "warning": None})

    return Starlette(routes=[Route("/health", health), Route("/parse", parse, methods=["POST"])])


def app_from_env() -> Starlette:
    return create_app(os.environ.get("IAKARE_PARSER_TOKEN") or None)
