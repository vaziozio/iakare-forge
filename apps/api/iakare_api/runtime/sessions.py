"""Session state in the database (BACKLOG M3-15/M3-18, ADR-0017): pending write actions, values given by the channel,
deletion of a session and the retention purge. Isolated by tenant, stack and session id."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from iakare_api.db import release
from iakare_api.models import PendingActionRow, SessionTurn, SessionValue, Stack, utcnow
from iakare_runtime.actions import PendingAction

MAX_VALUES = 20


def new_session_id() -> str:
    """Server-generated, not guessable (192 bits): whoever holds it can read the conversation until login (M5)."""
    return "s_" + secrets.token_urlsafe(24)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)  # SQLite returns naive UTC


def _action(row: PendingActionRow) -> PendingAction:
    return PendingAction(
        row.id,
        row.session_id,
        row.toolkit,
        row.tool,
        dict(row.arguments),
        row.arguments_hash,
        row.schema_hash,
        _aware(row.created_at),
        _aware(row.expires_at),
        row.status,
    )


class DbActions:
    """ActionStore over `pending_actions`. Every change is committed at once: a claimed action stays claimed even if
    the rest of the request fails, so a confirmation can never run twice."""

    def __init__(self, session: Session, stack: Stack, revision: int, owner: str | None = None) -> None:
        self.session = session
        self.stack = stack
        self.revision = revision
        self.owner = owner  # ADR-0051: "<credential>|<end user>"; actions of another owner are not seen here

    def propose(self, action: PendingAction) -> None:
        self.session.execute(
            update(PendingActionRow)
            .where(
                PendingActionRow.stack_id == self.stack.id,
                PendingActionRow.session_id == action.session_id,
                PendingActionRow.status == "pending",
                PendingActionRow.owner == self.owner,
            )
            .values(status="superseded", decided_at=utcnow())
        )
        self.session.add(
            PendingActionRow(
                id=action.id,
                tenant_id=self.stack.tenant_id,
                stack_id=self.stack.id,
                revision=self.revision,
                session_id=action.session_id,
                toolkit=action.toolkit,
                tool=action.tool,
                arguments=action.arguments,
                arguments_hash=action.arguments_hash,
                schema_hash=action.schema_hash,
                status="pending",
                owner=self.owner,
                created_at=action.created_at.astimezone(UTC),
                expires_at=action.expires_at.astimezone(UTC),
            )
        )
        self.session.commit()

    def pending(self, session_id: str, now: datetime) -> list[PendingAction]:
        rows = self.session.scalars(
            select(PendingActionRow)
            .where(
                PendingActionRow.stack_id == self.stack.id,
                PendingActionRow.session_id == session_id,
                PendingActionRow.status == "pending",
                PendingActionRow.expires_at > now.astimezone(UTC),
                PendingActionRow.owner == self.owner,
            )
            .order_by(PendingActionRow.created_at)
        ).all()
        out = [_action(r) for r in rows]
        release(self.session)
        return out

    def claim(self, action_id: str, session_id: str, now: datetime, *, approve: bool) -> PendingAction | str:
        done = self.session.execute(
            update(PendingActionRow)
            .where(
                PendingActionRow.id == action_id,
                PendingActionRow.stack_id == self.stack.id,
                PendingActionRow.session_id == session_id,
                PendingActionRow.status == "pending",
                PendingActionRow.expires_at > now.astimezone(UTC),
                PendingActionRow.owner == self.owner,
            )
            .values(status="executing" if approve else "rejected", decided_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        self.session.commit()
        row = self.session.get(PendingActionRow, action_id)
        if row is not None:
            self.session.refresh(row)
        if row is None or row.stack_id != self.stack.id or row.session_id != session_id or row.owner != self.owner:
            return "there is no such action in this conversation"  # another caller's action: as if it did not exist
        if getattr(done, "rowcount", 0) != 1:
            return "it expired; ask for it again" if row.status == "pending" else f"it was already handled ({row.status})"
        return _action(row)

    def finish(self, action_id: str, status: str, reason: str | None) -> None:
        self.session.execute(
            update(PendingActionRow)
            .where(PendingActionRow.id == action_id, PendingActionRow.stack_id == self.stack.id)
            .values(status=status, reason=(reason or None) and reason[:500])
        )
        self.session.commit()


def owner_of(credential: str, principal: str) -> str:
    """Who a conversation belongs to (ADR-0051, ADR-0052): the credential that calls and the end user it calls for."""
    return f"{credential}|{principal}"[:200]


def load_values(session: Session, stack: Stack, session_id: str, owner: str | None) -> dict[str, str]:
    rows = session.scalars(
        select(SessionValue).where(SessionValue.stack_id == stack.id, SessionValue.session_id == session_id, SessionValue.owner == owner)
    )
    return {r.key: r.value for r in rows}


def save_values(session: Session, stack: Stack, session_id: str, values: dict[str, str], owner: str | None) -> dict[str, str]:
    """Merge new values into the session's (a value given again replaces the old one); at most MAX_VALUES keys."""
    rows = session.scalars(
        select(SessionValue).where(SessionValue.stack_id == stack.id, SessionValue.session_id == session_id, SessionValue.owner == owner)
    )
    current = {r.key: r for r in rows}
    changed = False
    for key, value in values.items():
        if key in current:
            if current[key].value != value:
                current[key].value, current[key].updated_at, changed = value, utcnow(), True
        elif len(current) < MAX_VALUES:
            current[key] = SessionValue(
                tenant_id=stack.tenant_id, stack_id=stack.id, session_id=session_id, key=key, value=value, owner=owner
            )
            session.add(current[key])
            changed = True
    if changed:
        # Committed now: a request must not hold the database's write lock while the model answers.
        session.commit()
    return {k: r.value for k, r in current.items()}


def delete_session(session: Session, stack: Stack, session_id: str, owner: str | None = None) -> dict[str, int]:
    """Delete a conversation. With `owner` (a request), only that owner's rows; without (the platform: evaluations),
    every row of the session id."""
    counts = {}
    for name, model in (("turns", SessionTurn), ("values", SessionValue), ("actions", PendingActionRow)):
        where = [model.stack_id == stack.id, model.session_id == session_id]
        if owner is not None:
            where.append(model.owner == owner)
        result = session.execute(delete(model).where(*where))
        counts[name] = int(getattr(result, "rowcount", 0) or 0)
    session.commit()
    return counts


def purge(session: Session, tenant: str, *, retention: timedelta, now: datetime | None = None) -> dict[str, int]:
    """Delete one tenant's conversation turns, session values and decided or expired actions older than the
    retention period (the memory TTL only filters what is read; this removes the rows)."""
    cutoff = (now or utcnow()) - retention
    counts = {
        "turns": session.execute(delete(SessionTurn).where(SessionTurn.tenant_id == tenant, SessionTurn.created_at < cutoff)),
        "values": session.execute(delete(SessionValue).where(SessionValue.tenant_id == tenant, SessionValue.updated_at < cutoff)),
        "actions": session.execute(
            delete(PendingActionRow).where(PendingActionRow.tenant_id == tenant, PendingActionRow.created_at < cutoff)
        ),
    }
    session.commit()
    return {k: int(getattr(v, "rowcount", 0) or 0) for k, v in counts.items()}
