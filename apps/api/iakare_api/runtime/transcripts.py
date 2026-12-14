"""Evaluation answers, kept only where a project opted in (ADR-0050).

By default the evaluator keeps no answer, argument or tool result (ADR-0018). A project admin may keep the answers of
evaluation turns to read why a case failed:
- only evaluation turns, never real requests;
- personal identifiers redacted with the guardrail's patterns before anything is stored;
- sealed like a secret (a data key per turn, wrapped by the secrets master key): nothing is kept without one;
- deleted at `expires_at` (the project's `keepDays`, frozen into the run when it starts) and with the run.

Tool arguments and tool results are still never kept: only the tool names, the action proposed and the citations.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from iakare_api.models import EvalRun, EvalTranscript, Project, Stack, utcnow
from iakare_runtime.guardrails import redact_pii
from iakare_runtime.secrets import MAX_SECRET_BYTES, SealedSecret, SecretCipher

MAX_DAYS = 90
MAX_QUESTION = 1000
MAX_ANSWER = 3000
_BUDGET = MAX_SECRET_BYTES - 256  # what one sealed turn may hold


class TranscriptSetting(BaseModel):
    """A project's choice to keep evaluation answers, and for how long."""

    model_config = ConfigDict(extra="forbid")
    keepDays: int = Field(ge=1, le=MAX_DAYS)


def setting_of(project: Project) -> dict[str, Any] | None:
    return dict(project.eval_transcripts) if project.eval_transcripts else None


def frozen_for(session: Session, stack: Stack) -> dict[str, Any] | None:
    """The project's setting when a run starts: changing it later does not change what that run keeps."""
    project = session.get(Project, stack.project_id)
    return setting_of(project) if project else None


def _redacted(text: str | None, limit: int) -> tuple[str | None, dict[str, int], bool]:
    if text is None:
        return None, {}, False
    clean, counts = redact_pii(text)
    return clean[:limit], counts, len(clean) > limit


def turn_record(question: str, result: Any | None, error_code: str | None = None) -> dict[str, Any]:
    """What is kept of one turn: the question and the answer redacted, how it ended, the tools by name, the action
    proposed by tool name, the citations by file. Never arguments or tool results."""
    q, q_counts, q_cut = _redacted(question, MAX_QUESTION)
    answer = getattr(result, "answer", None) if result is not None else None
    a, a_counts, a_cut = _redacted(answer, MAX_ANSWER)
    redactions: dict[str, int] = {}
    for counts in (q_counts, a_counts):
        for kind, n in counts.items():
            redactions[kind] = redactions.get(kind, 0) + n
    out: dict[str, Any] = {"question": q, "answer": a, "redactions": redactions, "truncated": q_cut or a_cut}
    if result is None:
        return out | {"errorCode": error_code}
    pending = getattr(result, "pending_action", None) or None
    return out | {
        "stopReason": getattr(result, "stop_reason", None),
        "tools": [c.get("tool") for c in getattr(result, "tool_calls", None) or [] if isinstance(c, dict)],
        "pendingTool": pending.get("tool") if isinstance(pending, dict) else None,
        "citations": [
            {"n": c.get("n"), "filename": c.get("filename"), "page": c.get("page")}
            for c in getattr(result, "citations", None) or []
            if isinstance(c, dict)
        ],
    }


def _seal(cipher: SecretCipher, record: dict[str, Any]) -> SealedSecret:
    body = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    while len(body.encode("utf-8")) > _BUDGET and record.get("answer"):
        record = record | {"answer": record["answer"][: int(len(record["answer"]) * 0.8)], "truncated": True}
        body = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    return cipher.seal(body)


def keep(
    session: Session,
    cipher: SecretCipher,
    run: EvalRun,
    target: str,
    case_id: str,
    repetition: int,
    turns: list[dict[str, Any]],
    days: int,
) -> int:
    expires = utcnow() + timedelta(days=days)
    for i, record in enumerate(turns, start=1):
        sealed = _seal(cipher, record)
        session.add(
            EvalTranscript(
                tenant_id=run.tenant_id,
                run_id=run.id,
                target=target,
                case_id=case_id,
                repetition=repetition,
                turn=i,
                wrapped_key=sealed.wrapped_key,
                ciphertext=sealed.ciphertext,
                expires_at=expires,
            )
        )
    return len(turns)


def read(
    session: Session, cipher: SecretCipher | None, run: EvalRun, case_id: str | None = None, target: str | None = None
) -> list[dict[str, Any]]:
    if cipher is None:
        return []
    q = select(EvalTranscript).where(EvalTranscript.run_id == run.id, EvalTranscript.expires_at > utcnow())
    if case_id:
        q = q.where(EvalTranscript.case_id == case_id)
    if target:
        q = q.where(EvalTranscript.target == target)
    rows = session.scalars(q.order_by(EvalTranscript.target, EvalTranscript.case_id, EvalTranscript.repetition, EvalTranscript.turn))
    return [
        {"target": r.target, "caseId": r.case_id, "repetition": r.repetition, "turn": r.turn, "expiresAt": _utc_iso(r.expires_at)}
        | json.loads(cipher.open(SealedSecret(wrapped_key=r.wrapped_key, ciphertext=r.ciphertext)))
        for r in rows
    ]


def delete_for_project(session: Session, project: Project) -> int:
    """Every kept answer of the project's evaluations, when the project stops keeping them."""
    runs = select(EvalRun.id).join(Stack, Stack.id == EvalRun.stack_id).where(Stack.project_id == project.id)
    done = session.execute(delete(EvalTranscript).where(EvalTranscript.tenant_id == project.tenant_id, EvalTranscript.run_id.in_(runs)))
    return int(getattr(done, "rowcount", 0) or 0)


def _utc_iso(at: datetime) -> str:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()  # SQLite returns naive UTC


def purge(session: Session, tenant: str) -> int:
    """Delete the turns past their date (the worker's retention pass)."""
    done = session.execute(delete(EvalTranscript).where(EvalTranscript.tenant_id == tenant, EvalTranscript.expires_at <= utcnow()))
    return int(getattr(done, "rowcount", 0) or 0)
