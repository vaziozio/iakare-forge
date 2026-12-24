"""People's votes on evaluation answers (ADR-0061) and on real requests (ADR-0062).

A vote is a thumbs up or down on one turn of an evaluation run, by anyone who can read the kept answer, or on one real
request, by the caller that made it. The tables are append-only: a change is a new version, and the highest version is
the current vote. Votes hold no text and are never read by the report or the gate.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from iakare_api.errors import ProblemError
from iakare_api.models import EvalFeedback, EvalRun, Run, RunFeedback, Stack, utcnow
from iakare_api.runtime import evaluation, transcripts
from iakare_runtime.secrets import SecretCipher

Reason = Literal["incorrect", "incomplete", "unsupported", "wrong_action", "unclear", "other"]
Key = tuple[str, str, int, int]  # target, case, repetition, turn


class RunVoteIn(BaseModel):
    """`vote: null` withdraws the caller's vote."""

    model_config = ConfigDict(extra="forbid")
    vote: Literal["up", "down"] | None
    reason: Reason | None = None

    @model_validator(mode="after")
    def _reason_explains_a_thumbs_down(self) -> Self:
        if self.reason is not None and self.vote != "down":
            raise ValueError("a reason goes only with a thumbs down")
        return self


class VoteIn(RunVoteIn):
    target: str = Field(min_length=1, max_length=40)
    caseId: str = Field(min_length=1, max_length=80)
    repetition: int = Field(default=1, ge=1)
    turn: int = Field(ge=1)


def _iso(at: datetime) -> str:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()  # SQLite returns naive UTC


def _readable(session: Session, cipher: SecretCipher | None, run: EvalRun, body: VoteIn) -> bool:
    kept = transcripts.read(session, cipher, run, body.caseId, body.target)
    return any(t["answer"] for t in kept if (t["repetition"], t["turn"]) == (body.repetition, body.turn))


def vote(session: Session, cipher: SecretCipher | None, run: EvalRun, actor: str, body: VoteIn) -> bool:
    """Record the vote as a new version; False when it is already the current one."""
    last = session.scalars(
        select(EvalFeedback)
        .where(
            EvalFeedback.run_id == run.id,
            EvalFeedback.target == body.target,
            EvalFeedback.case_id == body.caseId,
            EvalFeedback.repetition == body.repetition,
            EvalFeedback.turn == body.turn,
            EvalFeedback.actor == actor,
        )
        .order_by(EvalFeedback.version.desc())
        .limit(1)
    ).first()
    new = body.vote or "cleared"
    if (last.vote, last.reason) == (new, body.reason) if last else new == "cleared":
        return False
    if body.vote and not _readable(session, cipher, run, body):
        raise ProblemError(
            409, "No answer to vote on", "A vote needs the answer kept for this turn (ADR-0050): it was not kept, is empty or expired."
        )
    session.add(
        EvalFeedback(
            tenant_id=run.tenant_id,
            run_id=run.id,
            target=body.target,
            case_id=body.caseId,
            repetition=body.repetition,
            turn=body.turn,
            actor=actor,
            version=last.version + 1 if last else 1,
            vote=new,
            reason=body.reason,
        )
    )
    try:
        session.flush()
    except IntegrityError:  # the same person voted twice at once: the unique version lets one through
        session.rollback()
        raise ProblemError(409, "Vote changed meanwhile", "Your vote on this turn changed at the same time. Send it again.") from None
    return True


def _verdicts(session: Session, run: EvalRun) -> dict[Key, dict[str, bool]]:
    """Per turn, what the checks and the judge's rubric said; a verdict that does not exist is absent."""
    out: dict[Key, dict[str, bool]] = {}
    for r in evaluation.results_of(session, run):
        for t in r.get("turns") or []:
            found: dict[str, bool] = {}
            if t.get("assertions"):
                found["checks"] = all(a["passed"] for a in t["assertions"])
            rubric = next((j for j in t.get("judged") or [] if j["metric"] == "task_success"), None)
            if rubric and rubric["status"] == "evaluated":
                found["judge"] = rubric["label"] == "pass"
            out[(r["target"], r["caseId"], r["repetition"], t["turn"])] = found
    return out


def _agreement(votes: list[tuple[Key, str]], verdicts: dict[Key, dict[str, bool]], source: str) -> dict[str, int] | None:
    pairs = [(v == "up", verdicts[k][source]) for k, v in votes if source in verdicts.get(k, {})]
    return {"compared": len(pairs), "agreed": sum(1 for person, machine in pairs if person == machine)} if pairs else None


def summary(session: Session, run: EvalRun, actor: str) -> dict[str, Any]:
    """Each person's vote per turn with its earlier versions, the counts, and the agreement over current votes."""
    rows = session.scalars(select(EvalFeedback).where(EvalFeedback.run_id == run.id).order_by(EvalFeedback.version)).all()
    history: dict[tuple[Key, str], list[EvalFeedback]] = {}
    for r in rows:
        history.setdefault(((r.target, r.case_id, r.repetition, r.turn), r.actor), []).append(r)
    items = []
    current: list[tuple[Key, str]] = []
    for (key, by), versions in sorted(history.items(), key=lambda kv: kv[0]):
        last = versions[-1]
        if last.vote != "cleared":
            current.append((key, last.vote))
        items.append(
            {
                "target": key[0],
                "caseId": key[1],
                "repetition": key[2],
                "turn": key[3],
                "by": by,
                "mine": by == actor,
                "vote": None if last.vote == "cleared" else last.vote,
                "reason": last.reason,
                "at": _iso(last.created_at),
                "earlier": [
                    {"vote": None if v.vote == "cleared" else v.vote, "reason": v.reason, "at": _iso(v.created_at)} for v in versions[:-1]
                ],
            }
        )
    verdicts = _verdicts(session, run) if current else {}
    return {
        "items": items,
        "up": sum(1 for _, v in current if v == "up"),
        "down": sum(1 for _, v in current if v == "down"),
        "agreement": {source: _agreement(current, verdicts, source) for source in ("checks", "judge")},
    }


# ---------------------------------------------------------------- real requests (ADR-0062)


def _vote_out(row: RunFeedback) -> dict[str, Any]:
    return {"vote": None if row.vote == "cleared" else row.vote, "reason": row.reason, "at": _iso(row.created_at)}


def vote_on_run(
    session: Session, stack: Stack, run_id: str, body: RunVoteIn, *, app_key_id: str | None, principal: str, impersonated_by: str | None
) -> dict[str, Any]:
    """Record the vote of the caller that made the request; for any other caller the run does not exist."""
    run = session.scalars(
        select(Run).where(
            Run.stack_id == stack.id,
            Run.id == run_id,
            Run.source == "request",
            Run.principal == principal,
            Run.app_key_id == app_key_id if app_key_id else Run.app_key_id.is_(None),
            Run.impersonated_by == impersonated_by if impersonated_by else Run.impersonated_by.is_(None),
        )
    ).first()
    if run is None:
        raise ProblemError(404, "Run not found")
    if run.status != "succeeded":
        raise ProblemError(409, "No answer to vote on", "This request failed: it gave no answer.")
    last = session.scalars(select(RunFeedback).where(RunFeedback.run_id == run.id).order_by(RunFeedback.version.desc()).limit(1)).first()
    new = body.vote or "cleared"
    if last is None and new == "cleared":
        return {"runId": run_id, "vote": None, "reason": None, "at": None}
    if last is None or (last.vote, last.reason) != (new, body.reason):
        last = RunFeedback(tenant_id=run.tenant_id, run_id=run.id, version=last.version + 1 if last else 1, vote=new, reason=body.reason)
        session.add(last)
        try:
            session.commit()
        except IntegrityError:  # two votes at once: the unique version lets one through
            session.rollback()
            raise ProblemError(409, "Vote changed meanwhile", "The vote on this request changed at the same time. Send it again.") from None
    return {"runId": run_id} | _vote_out(last)


def votes_of(session: Session, run_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Every version of the vote on each of these requests, oldest first."""
    out: dict[str, list[dict[str, Any]]] = {}
    if run_ids:
        for row in session.scalars(select(RunFeedback).where(RunFeedback.run_id.in_(run_ids)).order_by(RunFeedback.version)):
            out.setdefault(row.run_id, []).append(_vote_out(row))
    return out


def current(versions: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    return versions[-1] if versions and versions[-1]["vote"] else None


def online_votes(session: Session, stack: Stack, days: int, revision: int | None) -> dict[str, Any]:
    """Current votes on the window's real requests: the studio's test chat and the applications counted apart."""
    q = (
        select(RunFeedback, Run.app_key_id)
        .join(Run, Run.id == RunFeedback.run_id)
        .where(Run.stack_id == stack.id, Run.source == "request", Run.created_at >= utcnow() - timedelta(days=days))
        .order_by(RunFeedback.version)
    )
    if revision is not None:
        q = q.where(Run.revision == revision)
    last = {row.run_id: (row, key) for row, key in session.execute(q)}
    out: dict[str, Any] = {"studio": {"up": 0, "down": 0}, "apps": {"up": 0, "down": 0}, "reasons": {}}
    for row, key in last.values():
        if row.vote == "cleared":
            continue
        out["apps" if key else "studio"][row.vote] += 1
        if row.reason:
            out["reasons"][row.reason] = out["reasons"].get(row.reason, 0) + 1
    out["reasons"] = dict(sorted(out["reasons"].items()))
    return out
