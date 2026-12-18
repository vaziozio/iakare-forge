"""Write tools that run only after the user confirms (ADR-0017, BACKLOG M3-15).

When the model calls a write tool, nothing runs: the executor stores a *pending action* bound to the exact arguments,
the tool's schema hash, the conversation (session) and an expiry. Only a decision from the user runs it, once:
either an explicit decision sent by the client (a Confirm button), or, when the agent allows it, a reply that is
exactly a yes or a no while one action is pending. The model never confirms anything: a decision is read before the
model is called, from the user's own message or request.

Until login exists (M5) the approver is the user of the conversation; the contract does not change when the approver
becomes an authenticated user.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol

DEFAULT_TTL_SECONDS = 600
# Exact replies only (after lower-casing and removing punctuation): "sim, mas às 16h" is not a confirmation.
YES = frozenset(
    {"sim", "s", "confirmo", "confirmar", "confirma", "pode", "pode sim", "sim pode", "pode confirmar", "ok", "isso"}
    | {"yes", "y", "confirm", "confirmed", "go ahead"}
)
# "não, cancelar" declines whatever is pending: a booking is not made, and a cancellation is not done either.
NO = frozenset(
    {"nao", "n", "nao quero", "cancela", "cancelar", "desisto", "nao cancela", "nao cancelar", "nao confirmo"}
    | {"nao obrigado", "nao obrigada", "no", "nope", "cancel", "decline", "no cancel", "no cancel it", "no thanks"}
)


@dataclass(frozen=True)
class PendingAction:
    id: str
    session_id: str
    toolkit: str
    tool: str
    arguments: dict[str, Any]  # as the model gave them, without the arguments the platform binds
    arguments_hash: str
    schema_hash: str
    created_at: datetime
    expires_at: datetime
    status: str = "pending"  # pending | executing | executed | failed | rejected | superseded

    def public(self) -> dict[str, Any]:
        """What the user is asked to confirm (bound values such as a phone number are not part of it)."""
        return {
            "id": self.id,
            "toolkit": self.toolkit,
            "tool": self.tool,
            "arguments": self.arguments,
            "expiresAt": self.expires_at.isoformat(),
        }


@dataclass(frozen=True)
class Decision:
    approve: bool
    action_id: str | None = None  # None: the only pending action of the session


class ActionStore(Protocol):
    def propose(self, action: PendingAction) -> None:
        """Store a new pending action; any other pending action of the same session is superseded."""

    def pending(self, session_id: str, now: datetime) -> list[PendingAction]: ...

    def claim(self, action_id: str, session_id: str, now: datetime, *, approve: bool) -> PendingAction | str:
        """Atomically move a pending, unexpired action of this session to executing (approve) or rejected; a reason
        when that is not possible. A second claim of the same action always fails."""

    def finish(self, action_id: str, status: str, reason: str | None) -> None: ...


def new_action_id() -> str:
    return "act_" + secrets.token_urlsafe(12)


def arguments_hash(toolkit: str, tool: str, arguments: dict[str, Any], schema_hash: str) -> str:
    body = {"toolkit": toolkit, "tool": tool, "arguments": arguments, "schema": schema_hash}
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


_PUNCT = re.compile(r"[^\w\s]")


def reply_decision(text: str) -> bool | None:
    """True for an exact yes, False for an exact no, None for anything else."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    words = " ".join(_PUNCT.sub(" ", folded).split())
    if words in YES:
        return True
    if words in NO:
        return False
    return None


class InMemoryActions:
    """A process-local ActionStore for tests and single-process use; the API stores actions in the database."""

    def __init__(self) -> None:
        self.items: dict[str, PendingAction] = {}

    def propose(self, action: PendingAction) -> None:
        for key, other in list(self.items.items()):
            if other.session_id == action.session_id and other.status == "pending":
                self.items[key] = replace(other, status="superseded")
        self.items[action.id] = action

    def pending(self, session_id: str, now: datetime) -> list[PendingAction]:
        return [a for a in self.items.values() if a.session_id == session_id and a.status == "pending" and a.expires_at > now]

    def claim(self, action_id: str, session_id: str, now: datetime, *, approve: bool) -> PendingAction | str:
        action = self.items.get(action_id)
        if action is None or action.session_id != session_id:
            return "there is no such action in this conversation"
        if action.status != "pending":
            return f"it was already handled ({action.status})"
        if action.expires_at <= now:
            return "it expired; ask for it again"
        claimed = replace(action, status="executing" if approve else "rejected")
        self.items[action_id] = claimed
        return claimed

    def finish(self, action_id: str, status: str, reason: str | None) -> None:
        if action_id in self.items:
            self.items[action_id] = replace(self.items[action_id], status=status)
