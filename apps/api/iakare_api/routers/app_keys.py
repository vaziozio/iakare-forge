"""Application keys of a design (ADR-0051): create (shown once), list with usage, revoke. Operators and admins."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from iakare_api import app_keys
from iakare_api.auth import Deploy
from iakare_api.deps import get_session
from iakare_api.errors import ProblemError
from iakare_api.idempotency import IdempotentRoute
from iakare_api.models import AppKey, Run, utcnow
from iakare_api.services import audit, get_stack

SessionDep = Annotated[Session, Depends(get_session)]
router = APIRouter(prefix="/api/v1/stacks/{stack_id}/app-keys", tags=["app-keys"], route_class=IdempotentRoute)
MAX_KEYS = 50  # active keys per design


class AppKeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00-\x1f]+$")
    # A backend the operator trusts may name the end user (X-Iakare-Principal); otherwise every call is anonymous.
    assertPrincipal: bool = False
    expiresInDays: int | None = Field(default=None, ge=1, le=365)
    ratePerMinute: int = Field(default=60, ge=1, le=app_keys.MAX_RATE)


def _iso(at: datetime | None) -> str | None:
    if at is None:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()  # SQLite returns naive UTC


def _state(row: AppKey, now: datetime) -> str:
    if row.revoked_at is not None:
        return "revoked"
    if row.expires_at is not None and (row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)) <= now:
        return "expired"
    return "active"


def _out(row: AppKey, now: datetime, usage: dict[str, tuple[int, int]] | None = None) -> dict[str, Any]:
    day, month = (usage or {}).get(row.id, (0, 0))
    return {
        "id": row.id,
        "name": row.name,
        "prefix": f"{app_keys.KEY_PREFIX}{row.prefix}_…",  # enough to recognise the key, never the secret
        "status": _state(row, now),
        "assertPrincipal": row.assert_principal,
        "ratePerMinute": row.rate_per_minute,
        "createdBy": row.created_by,
        "createdAt": _iso(row.created_at),
        "expiresAt": _iso(row.expires_at),
        "revokedAt": _iso(row.revoked_at),
        "revokedBy": row.revoked_by,
        "lastUsedAt": _iso(row.last_used_at),
        "requests24h": day,
        "requests30d": month,
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_key(auth: Deploy, stack_id: str, body: AppKeyIn, session: SessionDep) -> dict[str, Any]:
    """The key is in this response only: it is stored as a hash and cannot be shown again."""
    stack = get_stack(session, auth.tenant, stack_id)
    active = session.scalar(select(func.count()).select_from(AppKey).where(AppKey.stack_id == stack.id, AppKey.revoked_at.is_(None)))
    if (active or 0) >= MAX_KEYS:
        raise ProblemError(409, "Too many keys", f"This design has {MAX_KEYS} active keys: revoke one first.")
    prefix, key = app_keys.new_key()
    now = utcnow()
    row = AppKey(
        tenant_id=stack.tenant_id,
        project_id=stack.project_id,
        stack_id=stack.id,
        name=body.name.strip(),
        prefix=prefix,
        key_hash=app_keys.digest(key),
        assert_principal=body.assertPrincipal,
        rate_per_minute=body.ratePerMinute,
        created_by=auth.user_id,
        created_at=now,
        expires_at=now + timedelta(days=body.expiresInDays) if body.expiresInDays else None,
    )
    session.add(row)
    session.flush()
    detail = {"name": row.name, "prefix": prefix, "assertPrincipal": row.assert_principal, "expiresInDays": body.expiresInDays}
    audit(session, auth.tenant, stack.project_id, "app_key.create", "app_key", row.id, detail)
    session.commit()
    return _out(row, now) | {"key": key}


@router.get("")
def list_keys(auth: Deploy, stack_id: str, session: SessionDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    now = utcnow()
    rows = session.scalars(select(AppKey).where(AppKey.stack_id == stack.id).order_by(AppKey.created_at.desc())).all()
    usage: dict[str, tuple[int, int]] = {}
    if rows:
        counts = session.execute(
            select(
                Run.app_key_id,
                func.sum(case((Run.created_at >= now - timedelta(days=1), 1), else_=0)),
                func.count(),
            )
            .where(Run.stack_id == stack.id, Run.app_key_id.in_([r.id for r in rows]), Run.created_at >= now - timedelta(days=30))
            .group_by(Run.app_key_id)
        ).all()
        usage = {str(k): (int(d or 0), int(m or 0)) for k, d, m in counts}
    return {"items": [_out(r, now, usage) for r in rows], "maxActive": MAX_KEYS}


@router.delete("/{key_id}")
def revoke_key(auth: Deploy, stack_id: str, key_id: str, session: SessionDep) -> dict[str, Any]:
    """Revoked at once, kept for the record: runs keep pointing at it."""
    stack = get_stack(session, auth.tenant, stack_id)
    row = session.get(AppKey, key_id)
    if row is None or row.stack_id != stack.id:
        raise ProblemError(404, "Key not found")
    now = utcnow()
    if row.revoked_at is None:
        row.revoked_at, row.revoked_by = now, auth.user_id
        audit(session, auth.tenant, stack.project_id, "app_key.revoke", "app_key", row.id, {"name": row.name, "prefix": row.prefix})
        session.commit()
    return _out(row, now)
