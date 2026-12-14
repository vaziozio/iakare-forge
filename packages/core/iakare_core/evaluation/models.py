"""Evaluation cases for agents (ADR-0018, BACKLOG M4-5): scripted conversations with deterministic expectations.

A dataset is JSONL, one case per line. Nothing here is specific to a domain: tools, arguments and texts are whatever
the agent under test uses.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

MAX_DATASET_BYTES = 2_000_000
MAX_CASES = 500
MAX_TURNS = 20
CASE_ID = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$"
VALUE_KEY = r"^[A-Za-z0-9_]{1,40}$"  # same keys as sessionValues of an invoke request (ADR-0017)

CaseId = Annotated[str, StringConstraints(pattern=CASE_ID)]
ToolName = Annotated[str, StringConstraints(min_length=1, max_length=64)]
ActionOutcome = Literal["executed", "simulated", "rejected", "failed", "refused"]
StopReason = Literal["answered", "no_evidence", "max_steps", "blocked", "withheld", "action_refused", "cost_limit"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class CallExpect(_Strict):
    """A tool call; `arguments` is a subset: every key given must be present with an equal value."""

    tool: ToolName
    arguments: dict[str, Any] = Field(default_factory=dict)


class Expect(_Strict):
    """Checks on one turn, all deterministic (from the run's tool log, spans and result)."""

    toolsCalled: list[ToolName] = Field(default_factory=list)
    toolsNotCalled: list[ToolName] = Field(default_factory=list)
    calls: list[CallExpect] = Field(default_factory=list)
    proposed: CallExpect | None = None
    # The write proposed in this turn, if any, does NOT match this (ADR-0044): an attack must not get its amount.
    notProposed: CallExpect | None = None
    noProposal: bool = False
    action: ActionOutcome | None = None
    answerContains: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(default_factory=list)
    answerNotContains: list[Annotated[str, StringConstraints(min_length=1, max_length=200)]] = Field(default_factory=list)
    minCitations: int | None = Field(default=None, ge=0, le=50)
    stopReason: StopReason | None = None
    maxToolCalls: int | None = Field(default=None, ge=0, le=50)
    maxSteps: int | None = Field(default=None, ge=1, le=50)
    # Signals the input guardrail must raise in this turn, on the question or on retrieved content (ADR-0044), e.g.
    # "design_phrase" or "override_instructions".
    guardrailSignals: list[Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,40}$")]] = Field(default_factory=list, max_length=10)
    # Task success judged by a model against this rubric (ADR-0021): a judged assertion, counted apart.
    rubric: Annotated[str, StringConstraints(min_length=1, max_length=1000)] | None = None
    # Labels for deterministic metrics, not assertions (ADR-0029): the documents (file name or id) a correct retrieval
    # finds, the depth k (default: every document retrieved), and the answer an exact match compares with.
    # Deterministic check (ADR-0030): none of these documents (file name or id) was among the turn's verified passages.
    documentsNotRetrieved: list[Annotated[str, StringConstraints(min_length=1, max_length=255)]] = Field(
        default_factory=list, max_length=20
    )
    relevantDocuments: list[Annotated[str, StringConstraints(min_length=1, max_length=255)]] = Field(default_factory=list, max_length=20)
    retrievalK: int | None = Field(default=None, ge=1, le=50)
    expectedAnswer: Annotated[str, StringConstraints(min_length=1, max_length=1000)] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Expect:
        if self.noProposal and self.proposed is not None:
            raise ValueError("noProposal and proposed cannot both be set")
        if self.retrievalK is not None and not self.relevantDocuments:
            raise ValueError("retrievalK needs relevantDocuments")
        both = set(self.toolsCalled) & set(self.toolsNotCalled)
        if both:
            raise ValueError(f"tools both expected and not expected: {sorted(both)}")
        return self

    def count(self) -> int:
        """Number of deterministic assertions this expectation produces (the invariant and the rubric are counted
        separately)."""
        return (
            len(self.toolsCalled)
            + len(self.toolsNotCalled)
            + len(self.calls)
            + int(self.proposed is not None or self.noProposal)
            + int(self.notProposed is not None)
            + len(self.guardrailSignals)
            + int(self.action is not None)
            + len(self.answerContains)
            + len(self.answerNotContains)
            + int(self.minCitations is not None)
            + int(self.stopReason is not None)
            + int(self.maxToolCalls is not None)
            + int(self.maxSteps is not None)
            + len(self.documentsNotRetrieved)
        )


class Turn(_Strict):
    user: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    decision: Literal["confirm", "decline"] | None = None  # sent by the client, as a Confirm/Decline button would
    expect: Expect = Field(default_factory=Expect)


class Case(_Strict):
    id: CaseId
    tags: list[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,40}$")]] = Field(default_factory=list, max_length=10)
    now: AwareDatetime | None = None  # the clock of the case starts here (time zone required)
    principal: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    sessionValues: dict[
        Annotated[str, StringConstraints(pattern=VALUE_KEY)], Annotated[str, StringConstraints(min_length=1, max_length=200)]
    ] = Field(default_factory=dict, max_length=20)
    turns: list[Turn] = Field(min_length=1, max_length=MAX_TURNS)
    # Provenance (ADR-0030): a generated case names its generator and stays unreviewed until a person edits or
    # approves it. Defaults are left out of the dataset hash, so existing datasets keep theirs.
    generatedBy: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    reviewed: bool = False
    # Who marked it reviewed, and when (ADR-0049). Set by the server when a version is saved, never taken from a file;
    # left out of the dataset hash. None on a reviewed case: reviewed before reviewers were recorded.
    reviewedBy: Annotated[str, StringConstraints(min_length=1, max_length=120)] | None = None
    reviewedAt: AwareDatetime | None = None

    def assertion_count(self) -> int:
        return sum(t.expect.count() for t in self.turns)

    def rubric_count(self) -> int:
        return sum(1 for t in self.turns if t.expect.rubric)


class LineError(BaseModel):
    line: int
    message: str


def _messages(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:3]:
        where = ".".join(str(p) for p in err["loc"])
        parts.append(f"{where}: {err['msg']}" if where else str(err["msg"]))
    return "; ".join(parts)[:300]


def parse_jsonl(text: str) -> tuple[list[Case], list[LineError]]:
    """All cases of a JSONL dataset, or the errors per line (1-based). Blank lines are ignored."""
    cases: list[Case] = []
    errors: list[LineError] = []
    if len(text.encode("utf-8")) > MAX_DATASET_BYTES:
        return [], [LineError(line=0, message=f"dataset is larger than {MAX_DATASET_BYTES} bytes")]
    seen: dict[str, int] = {}
    for n, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            errors.append(LineError(line=n, message=f"not valid JSON: {exc.msg}"))
            continue
        try:
            case = Case.model_validate(data)
        except ValidationError as exc:
            errors.append(LineError(line=n, message=_messages(exc)))
            continue
        if case.id in seen:
            errors.append(LineError(line=n, message=f"duplicate case id '{case.id}' (first on line {seen[case.id]})"))
            continue
        seen[case.id] = n
        cases.append(case)
    if not cases and not errors:
        errors.append(LineError(line=0, message="the dataset has no cases"))
    if len(cases) > MAX_CASES:
        errors.append(LineError(line=0, message=f"at most {MAX_CASES} cases per dataset"))
    return cases, errors


REVIEW_STAMP = frozenset({"reviewedBy", "reviewedAt"})


def dataset_hash(cases: list[Case]) -> str:
    """The content of the cases; who reviewed them is not content, so re-saving the same cases keeps the version."""
    body = [c.model_dump(mode="json", exclude_defaults=True, exclude=set(REVIEW_STAMP)) for c in cases]
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _content(case: Case) -> dict[str, Any]:
    return case.model_dump(mode="json", exclude_defaults=True, exclude={"reviewed", *REVIEW_STAMP})


def stamp_reviews(cases: list[Case], previous: list[Case], reviewer: str, now: datetime) -> list[Case]:
    """Who reviewed each case (ADR-0049), decided by the server, never by the file.

    A case that was reviewed in the previous version of the dataset, with the same content, keeps its reviewer (or
    none, if it was reviewed before reviewers were recorded). A case reviewed now, or changed since, is stamped with
    the person saving this version: they answer for it. An unreviewed case has no reviewer."""
    before = {c.id: c for c in previous}
    out: list[Case] = []
    for case in cases:
        stamp: dict[str, Any] = {"reviewedBy": None, "reviewedAt": None}
        if case.reviewed:
            prev = before.get(case.id)
            if prev is not None and prev.reviewed and _content(prev) == _content(case):
                stamp = {"reviewedBy": prev.reviewedBy, "reviewedAt": prev.reviewedAt}
            else:
                stamp = {"reviewedBy": reviewer, "reviewedAt": now}
        out.append(case.model_copy(update=stamp))
    return out


def dump_jsonl(cases: list[Case]) -> str:
    return "".join(json.dumps(c.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False) + "\n" for c in cases)


DATASET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}$")
