"""Application keys (ADR-0051, ADR-0032 phase A3): how an application outside the studio calls a released app.

A key is `iak_<prefix>_<secret>`:
- the prefix is random and stored as is, to find the key and to show it in lists;
- the whole key is stored only as a SHA-256 hash and compared in constant time; it is shown once, when created.

Both parts are random (24 bytes of secret), so a plain hash is enough: there is no password to stretch.

A key works only on `/runtime/v1`, only for its design, and lets its caller run the app (`stack:run`) and list it
in the catalog. It never reads designs, documents, evaluations or secrets.

Who the end user is, is the calling application's claim:
- by default a key's requests run as the anonymous principal, which reads only documents shared with everyone;
- a key created with `assertPrincipal` (a backend the operator trusts) may name the end user in `X-Iakare-Principal`,
  and each run records the key that did.

Requests per minute are limited per key in the database (ADR-0057), so every API replica counts against the same
limit.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from iakare_api.errors import ProblemError
from iakare_api.models import AppKey, AppKeyUsage, utcnow

KEY_PREFIX = "iak_"
ANONYMOUS = "anonymous"
TOUCH_EVERY = timedelta(seconds=60)  # last_used_at is written at most once a minute per key
MAX_RATE = 6000


@dataclass(frozen=True)
class KeyGrant:
    """What an authenticated application key may do: run one design of one project."""

    key_id: str
    project_id: str
    stack_id: str
    assert_principal: bool


def is_app_key(token: str) -> bool:
    return token.startswith(KEY_PREFIX)


def digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def new_key() -> tuple[str, str]:
    """(prefix, whole key). The prefix uses no underscore, so the key splits unambiguously."""
    prefix = secrets.token_hex(6)  # 12 hex characters
    return prefix, f"{KEY_PREFIX}{prefix}_{secrets.token_urlsafe(24)}"


def _prefix_of(key: str) -> str | None:
    body = key[len(KEY_PREFIX) :]
    prefix, sep, secret = body.partition("_")
    if not sep or not secret or len(prefix) != 12 or len(key) > 200:
        return None
    return prefix


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def authenticate(session: Session, key: str, now: datetime | None = None) -> AppKey:
    """The key's row, or 401. The reason is for the log only; the client always gets the same answer."""
    prefix = _prefix_of(key)
    row = session.scalar(select(AppKey).where(AppKey.prefix == prefix)) if prefix else None
    expected = row.key_hash if row is not None else digest("absent")
    matches = hmac.compare_digest(expected, digest(key))  # same work whether or not the prefix exists
    now = now or utcnow()
    reason = None
    if row is None or not matches:
        reason = "unknown key"
    elif row.revoked_at is not None:
        reason = "revoked"
    elif row.expires_at is not None and _utc(row.expires_at) <= now:
        reason = "expired"
    if reason is not None or row is None:
        raise KeyRejected(reason or "unknown key")
    return row


class KeyRejected(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def touch(session: Session, row: AppKey, now: datetime | None = None) -> None:
    """Record use, at most once a minute (a write per request would cost more than it tells)."""
    now = now or utcnow()
    if row.last_used_at is None or _utc(row.last_used_at) <= now - TOUCH_EVERY:
        session.execute(update(AppKey).where(AppKey.id == row.id).values(last_used_at=now))
        session.commit()


def check_rate(session: Session, key_id: str, per_minute: int, now: float | None = None) -> None:
    """Count this request against the key's limit, shared by every API replica (ADR-0057), or refuse it with 429.

    One row per key and UTC minute, incremented atomically. The last 60 seconds are estimated as this minute's count
    plus the previous minute's, weighted by how much of it is still inside the window (a sliding-window counter): no
    burst of twice the rate at a minute boundary, and two rows per key instead of one per request. A refused request is
    not counted, so a client that waits for Retry-After gets through.
    """
    now = time.time() if now is None else now
    minute = int(now // 60)
    into = now - minute * 60
    dialect = session.get_bind().dialect.name
    insert = postgresql.insert if dialect == "postgresql" else sqlite.insert
    upsert = (
        insert(AppKeyUsage)
        .values(key_id=key_id, minute=minute, count=1)
        .on_conflict_do_update(index_elements=[AppKeyUsage.key_id, AppKeyUsage.minute], set_={"count": AppKeyUsage.count + 1})
        .returning(AppKeyUsage.count)
    )
    current = int(session.execute(upsert).scalar_one())
    previous = int(session.scalar(select(AppKeyUsage.count).where(AppKeyUsage.key_id == key_id, AppKeyUsage.minute == minute - 1)) or 0)
    weight = (60 - into) / 60
    if previous * weight + current <= per_minute:
        session.commit()
        return
    session.execute(
        update(AppKeyUsage).where(AppKeyUsage.key_id == key_id, AppKeyUsage.minute == minute).values(count=AppKeyUsage.count - 1)
    )
    session.commit()
    raise ProblemError(
        429,
        "Too many requests",
        f"This application key allows {per_minute} requests per minute.",
        headers={"Retry-After": str(_retry_after(previous, current, per_minute, into))},
    )


def _retry_after(previous: int, current: int, per_minute: int, into: float) -> int:
    """Seconds until one more request fits: when the previous minute's share has shrunk enough, or the next minute."""
    if current > per_minute or previous == 0:
        return max(1, math.ceil(60 - into))
    # previous * (60 - into - t) / 60 + current <= per_minute
    wait = 60 - into - (per_minute - current) * 60 / previous
    return max(1, math.ceil(wait))


def purge_usage(session: Session, now: float | None = None) -> int:
    """Delete counters older than the previous minute: they no longer count."""
    minute = int((time.time() if now is None else now) // 60)
    done = session.execute(delete(AppKeyUsage).where(AppKeyUsage.minute < minute - 1))
    session.commit()
    return int(getattr(done, "rowcount", 0) or 0)
