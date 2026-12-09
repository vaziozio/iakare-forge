"""Golden set generation through the API (ADR-0030): selected documents → sampled passages → planner model → cases.
Nothing is stored: the cases go to the review screen, and saving them is a separate upload."""

from __future__ import annotations

import logging
import math
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.errors import ProblemError
from iakare_api.models import ChunkRow, Document, KnowledgeBase, Stack
from iakare_api.runtime.deps import RuntimeDeps
from iakare_core.evaluation import golden
from iakare_runtime import planner
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Provider

log = logging.getLogger("iakare.golden")
MAX_DOCUMENTS = 20
TIMEOUT_S = 90.0


def documents(session: Session, stack: Stack, ids: list[str]) -> list[Document]:
    """The selected documents, all indexed and of this stack; a private one only when named here."""
    if len(set(ids)) > MAX_DOCUMENTS:
        raise ProblemError(422, "Too many documents", f"Select at most {MAX_DOCUMENTS} documents.")
    if not ids:
        return []
    rows = session.scalars(
        select(Document)
        .join(KnowledgeBase, KnowledgeBase.id == Document.kb_id)
        .where(KnowledgeBase.stack_id == stack.id, Document.id.in_(set(ids)))
    ).all()
    found = {d.id: d for d in rows}
    missing = sorted(set(ids) - set(found))
    if missing:
        raise ProblemError(404, "Document not found", f"{len(missing)} selected document(s) are not in this stack.")
    not_ready = sorted(d.filename for d in rows if d.status != "indexed")
    if not_ready:
        raise ProblemError(409, "Documents not indexed", f"Only indexed documents can be used: {', '.join(not_ready)[:300]}.")
    return sorted(rows, key=lambda d: d.filename)


def suggestion(docs: list[Document]) -> dict[str, Any]:
    size = golden.suggest_size(len(docs), sum(1 for d in docs if golden.EVERYONE not in d.acl))
    return {"answerable": size.answerable, "accessDenied": size.access_denied, "negative": size.negative, "reason": size.reason}


def passages(session: Session, docs: list[Document], per_document: int) -> list[golden.Passage]:
    by_doc: dict[str, list[golden.Passage]] = {}
    for d in docs:
        chunks = session.scalars(select(ChunkRow).where(ChunkRow.document_id == d.id).order_by(ChunkRow.ordinal)).all()
        by_doc[d.id] = [golden.Passage(d.id, d.filename, c.page, c.text, tuple(d.acl)) for c in chunks]
    return golden.sample(by_doc, per_document)


def has_tools(stack: Stack) -> bool:
    return any(str(n.get("componentRef", "")).startswith("toolkit.") for n in stack.draft.get("nodes", []))


async def generate(
    provider: Provider,
    kind: str,
    model: str,
    deps: RuntimeDeps,
    stack: Stack,
    description: str,
    docs: list[Document],
    found: list[golden.Passage],
    size: golden.Size,
) -> dict[str, Any]:
    """One planner call, one repair at most. An invalid reply is refused with its errors: nothing is made up instead."""
    gate = deps.planner_gate
    refusal = gate.refusal()
    if refusal:
        raise ProblemError(429, "Planner limit reached", refusal)
    temperature, _ = planner.planner_temperature(kind, model)
    messages = [ChatMessage("user", golden.user_prompt(description, found, len(found), size.negative))]
    tokens_in = tokens_out = 0
    started = time.monotonic()
    errors: list[str] = []
    reply: golden.Reply | None = None
    for attempt in range(2):
        try:
            completion = await provider.generate(
                ChatRequest(
                    model=model,
                    system=golden.system_prompt(),
                    messages=list(messages),
                    max_output_tokens=8192,
                    temperature=temperature,
                    timeout_s=TIMEOUT_S,
                    json_output=True,
                )
            )
        except RuntimeFailure as exc:
            gate.record(tokens_in, tokens_out)
            raise ProblemError(502, "Planner unavailable", f"{exc.code.value}: {exc.message}"[:300]) from None
        tokens_in += completion.input_tokens or 0
        tokens_out += completion.output_tokens or 0
        reply, errors = golden.parse_reply(completion.text, len(found))
        if reply is not None:
            break
        if attempt == 0:
            messages += [ChatMessage("assistant", completion.text), ChatMessage("user", golden.repair_prompt(errors))]
    gate.record(tokens_in, tokens_out)
    if reply is None:
        raise ProblemError(502, "Planner reply invalid", "the reply was still invalid after one repair", extra={"errors": errors})
    generated_by = f"{golden.PROMPT_VERSION} {kind}:{model}"
    cases = golden.build_cases(reply, found, size, has_tools=has_tools(stack), generated_by=generated_by)
    log.info("golden set stack=%s cases=%d passages=%d model=%s:%s", stack.id, len(cases), len(found), kind, model)
    return {
        "cases": [c.model_dump(mode="json", exclude_defaults=True) for c in cases],
        "generatedBy": generated_by,
        "size": {"answerable": size.answerable, "accessDenied": size.access_denied, "negative": size.negative, "reason": size.reason},
        "passagesSent": len(found),
        "documentsSent": sorted({p.filename for p in found}),
        "repairs": 1 if messages[1:] else 0,
        "usage": {"inputTokens": tokens_in, "outputTokens": tokens_out, "source": "provider-reported"},
        "latencyMs": round((time.monotonic() - started) * 1000, 1),
        "note": "AI-generated and not reviewed: edit or approve each case before trusting it",
    }


def per_document(size: golden.Size, docs: int) -> int:
    return max(1, math.ceil(max(size.answerable, 1) / max(docs, 1)))
