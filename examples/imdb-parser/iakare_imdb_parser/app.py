"""The parser service (contract parse@1, ADR-0033): ``POST /parse`` with one year of the IMDb dataset as CSV.

Logs carry sizes and timing only, never rows. An optional bearer token (``IAKARE_PARSER_TOKEN``) protects ``/parse``.
"""

from __future__ import annotations

import hmac
import logging
import os
import time
from urllib.parse import unquote

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from iakare_imdb_parser.report import PARSER, ReportError, report

log = logging.getLogger("iakare.imdb_parser")
MAX_BYTES = 20_000_000
ACCEPTED = "text/csv"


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
        if mime != ACCEPTED:
            return _problem(415, f"this service reads {ACCEPTED} only")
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
            sections = report(bytes(body))
        except ReportError as exc:
            log.info("rejected bytes=%d reason=%s", len(body), exc)
            return _problem(422, str(exc))
        log.info("parsed file=%s bytes=%d sections=%d ms=%d", name, len(body), len(sections), (time.monotonic() - started) * 1000)
        return JSONResponse({"parser": PARSER, "pages": [{"number": s.number, "text": s.text} for s in sections], "warning": None})

    return Starlette(routes=[Route("/health", health), Route("/parse", parse, methods=["POST"])])


def app_from_env() -> Starlette:
    return create_app(os.environ.get("IAKARE_PARSER_TOKEN") or None)
