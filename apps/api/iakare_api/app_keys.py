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

Requests per minute are limited per key, in this process. Several API processes each apply the limit; a shared limit
needs a shared store, which is not here yet.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from iakare_api.errors import ProblemError
from iakare_api.models import AppKey, utcnow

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


class RateLimiter:
    """Requests per minute per key, a sliding window in memory (this process)."""

    def __init__(self) -> None:
        self._seen: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key_id: str, per_minute: int, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            window = self._seen.setdefault(key_id, deque())
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= per_minute:
                retry = max(1, int(60 - (now - window[0])) + 1)
                raise ProblemError(
                    429,
                    "Too many requests",
                    f"This application key allows {per_minute} requests per minute.",
                    headers={"Retry-After": str(retry)},
                )
            window.append(now)
