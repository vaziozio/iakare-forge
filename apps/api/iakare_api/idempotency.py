"""`Idempotency-Key` on the control plane's POST endpoints (ADR-0059, BACKLOG M1-D6).

A client that did not get an answer (a timeout, a dropped connection) sends the same request again with the same key,
and the work is done once: the second request gets the first one's response.

- The key is reserved in its own transaction *before* the endpoint runs, so two simultaneous requests cannot both run.
- A success is stored and replayed. A 4xx changed nothing, so it frees the key. Anything else (a 5xx, a crash) leaves
  the key without a result: repeats get 409, because running again could do the work twice.
- A key belongs to the tenant and the caller, and to one request: method, path, query, body and *Ask as* user.
- An endpoint opts in with the `Idempotent` dependency, declared after its permission. Every other POST refuses the
  header: ignoring it would let a client believe that a repeat is safe.

Only endpoints whose responses hold nothing secret opt in, since the response is stored until the key expires.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, Header, Request, Response
from fastapi.dependencies.models import Dependant
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import CursorResult, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from iakare_api.auth import CurrentPrincipal
from iakare_api.db import Database
from iakare_api.errors import ProblemError
from iakare_api.models import IdempotencyKey, utcnow

log = logging.getLogger("iakare.idempotency")
HEADER = "idempotency-key"
TTL = timedelta(hours=24)
KEY = re.compile(r"^[\x21-\x7e]{1,200}$")


@dataclass(frozen=True)
class Reservation:
    tenant: str
    actor: str
    key_hash: str

    @property
    def pk(self) -> tuple[str, str, str]:
        return (self.tenant, self.actor, self.key_hash)


class _Replay(Exception):
    def __init__(self, status: int, body: str, etag: str | None) -> None:
        super().__init__("replayed")
        self.status, self.body, self.etag = status, body, etag


def _fingerprint(request: Request, body: bytes) -> str:
    parts = [request.method, request.url.path, request.url.query, request.headers.get("x-iakare-principal", "")]
    parts.append(hashlib.sha256(body).hexdigest())
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=utcnow().tzinfo)


def reserve(db: Database, reservation: Reservation, fingerprint: str, now: datetime | None = None) -> None:
    """Take the key, or raise: `_Replay` with the stored response, or the problem that explains why not."""
    now = now or utcnow()
    with db.tenant(reservation.tenant, reservation.actor) as session:
        for _ in range(2):
            session.add(
                IdempotencyKey(
                    tenant_id=reservation.tenant,
                    actor=reservation.actor,
                    key_hash=reservation.key_hash,
                    fingerprint=fingerprint,
                    created_at=now,
                )
            )
            try:
                session.commit()
                return
            except IntegrityError:
                session.rollback()
            row = session.get(IdempotencyKey, reservation.pk)
            if row is None:  # freed meanwhile by the request that held it
                continue
            if _aware(row.created_at) <= now - TTL:
                # Only the row just read: another request may already have replaced it.
                stale = delete(IdempotencyKey).where(*_where(reservation), IdempotencyKey.created_at == row.created_at)
                session.execute(stale)
                session.commit()
                session.expunge_all()
                continue
            if row.fingerprint != fingerprint:
                raise ProblemError(422, "Idempotency key reused", "This Idempotency-Key was already used for a different request.")
            if row.response_status is None:
                raise ProblemError(
                    409,
                    "Request not finished",
                    "A request with this Idempotency-Key is still running, or ended without a result. "
                    "Check whether it took effect before sending it again with a new key.",
                )
            raise _Replay(row.response_status, row.response_body or "", row.response_etag)
    raise ProblemError(409, "Try again", "Another request with this Idempotency-Key is being handled.")


def _where(reservation: Reservation) -> tuple[Any, ...]:
    return (
        IdempotencyKey.tenant_id == reservation.tenant,
        IdempotencyKey.actor == reservation.actor,
        IdempotencyKey.key_hash == reservation.key_hash,
    )


def complete(db: Database, reservation: Reservation, status: int, body: str, etag: str | None) -> None:
    with db.tenant(reservation.tenant, reservation.actor) as session:
        values = {"response_status": status, "response_body": body, "response_etag": etag}
        session.execute(update(IdempotencyKey).where(*_where(reservation)).values(**values))
        session.commit()


def release(db: Database, reservation: Reservation) -> None:
    with db.tenant(reservation.tenant, reservation.actor) as session:
        session.execute(delete(IdempotencyKey).where(*_where(reservation)))
        session.commit()


def purge(session: Session, tenant: str, now: datetime | None = None) -> int:
    """Delete this tenant's expired keys and the responses stored with them."""
    limit = (now or utcnow()) - TTL
    done = session.execute(delete(IdempotencyKey).where(IdempotencyKey.tenant_id == tenant, IdempotencyKey.created_at <= limit))
    session.commit()
    return done.rowcount if isinstance(done, CursorResult) else 0


async def idempotent(
    request: Request,
    principal: CurrentPrincipal,
    idempotency_key: Annotated[str | None, Header(description="Repeat a request safely: the same key and body run once.")] = None,
) -> None:
    if idempotency_key is None:
        return
    key = idempotency_key.strip()
    if len(key) > 1 and key[0] == key[-1] == '"':  # a structured-field string, as the IETF draft writes it
        key = key[1:-1]
    if not KEY.match(key):
        raise ProblemError(400, "Invalid Idempotency-Key", "Use 1-200 visible ASCII characters, for example a UUID.")
    if "transfer-encoding" in request.headers:  # the body is read whole: its size must be known (and limited) first
        raise ProblemError(411, "Length required", "A request with an Idempotency-Key needs a Content-Length.")
    reservation = Reservation(principal.tenant, principal.user_id, hashlib.sha256(key.encode()).hexdigest())
    fingerprint = _fingerprint(request, await request.body())
    await run_in_threadpool(reserve, request.app.state.db, reservation, fingerprint)
    request.state.idempotency = reservation


Idempotent = Annotated[None, Depends(idempotent)]


def supports(dependant: Dependant) -> bool:
    return any(d.call is idempotent or supports(d) for d in dependant.dependencies)


class IdempotentRoute(APIRoute):
    """Stores the response of an endpoint that declares `Idempotent`, and refuses the header on any other POST."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()
        supported = supports(self.dependant)

        async def handler(request: Request) -> Response:
            if not supported:
                if request.method == "POST" and HEADER in request.headers:
                    raise ProblemError(400, "Idempotency-Key not supported", "This endpoint does not support Idempotency-Key. Remove it.")
                return await original(request)
            try:
                response = await original(request)
            except _Replay as replay:
                headers = {"Idempotency-Replayed": "true"} | ({"ETag": replay.etag} if replay.etag else {})
                return Response(replay.body, status_code=replay.status, media_type="application/json", headers=headers)
            except (ProblemError, RequestValidationError, StarletteHTTPException) as exc:
                await self._failed(request, _status_of(exc))
                raise
            await self._finished(request, response)
            return response

        return handler

    @staticmethod
    async def _failed(request: Request, status: int) -> None:
        reservation: Reservation | None = getattr(request.state, "idempotency", None)
        if reservation is not None and status < 500:
            await run_in_threadpool(release, request.app.state.db, reservation)

    async def _finished(self, request: Request, response: Response) -> None:
        reservation: Reservation | None = getattr(request.state, "idempotency", None)
        if reservation is None:
            return
        if response.status_code >= 400:
            await self._failed(request, response.status_code)
            return
        body = bytes(response.body).decode("utf-8")
        try:
            await run_in_threadpool(complete, request.app.state.db, reservation, response.status_code, body, response.headers.get("etag"))
        except Exception:  # the work is done: answer it; a repeat gets 409, never a second run
            log.exception("idempotency: the response could not be stored")


def _status_of(exc: ProblemError | RequestValidationError | StarletteHTTPException) -> int:
    if isinstance(exc, ProblemError):
        return exc.status
    return exc.status_code if isinstance(exc, StarletteHTTPException) else 422
