"""Knowledge bases: documents, chunks, versioned indexes and the ingestion/reindex jobs (spec 11, ADR-0009/0011).

A knowledge base belongs to one stack and one vector.qdrant node. Collections are versioned (ik_<key>_v<n>) and
served through an alias (ik_<key>), so a reindex swaps atomically and a failed build never replaces a working index.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iakare_api.db import release
from iakare_api.errors import ProblemError
from iakare_api.models import (
    ChunkRow,
    Document,
    DocumentBlob,
    IndexVersion,
    Job,
    KnowledgeBase,
    SessionTurn,
    Stack,
    StackRevision,
    utcnow,
)
from iakare_api.runtime.deps import RuntimeDeps
from iakare_api.runtime.secret_store import make_lookup
from iakare_core.ir.models import StackSpec
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import ActiveIndex, ChunkRecord, IngestionPlan, NotRunnable, compile_ingestion
from iakare_runtime.factory import embedding_fingerprint, embedding_kind
from iakare_runtime.ingest.chunk import CHUNKER_VERSIONS, chunk_pages
from iakare_runtime.ingest.parse import PARSER_VERSION, Parsed, parse_document
from iakare_runtime.providers.base import ChatMessage
from iakare_runtime.vector import EVERYONE, alias_name, collection_name

log = logging.getLogger("iakare.knowledge")

DEFAULT_MIME = frozenset({"application/pdf", "text/plain", "text/markdown"})
# What parser.pdf-text reads; a parser service reads the types its node lists (ADR-0033).
PDF_TEXT_MIME = DEFAULT_MIME
VISIBILITY = ("everyone", "private")


def acl_for(visibility: str, principal: str) -> list[str]:
    if visibility not in VISIBILITY:
        raise ProblemError(422, "Invalid visibility", "Use 'everyone' or 'private'.")
    return [EVERYONE] if visibility == "everyone" else [principal]


def visibility_of(acl: list[str]) -> str:
    return "everyone" if EVERYONE in acl else "private"


def revision_spec(row: StackRevision) -> StackSpec:
    return StackSpec.model_validate(row.content)


def latest_revision(session: Session, stack: Stack) -> StackRevision | None:
    if stack.latest_revision == 0:
        return None
    return session.scalar(select(StackRevision).where(StackRevision.stack_id == stack.id, StackRevision.revision == stack.latest_revision))


def ingestion_plan(session: Session, stack: Stack, registry: Registry) -> tuple[StackRevision, IngestionPlan]:
    row = latest_revision(session, stack)
    if row is None:
        raise ProblemError(409, "No revision yet", "Save a revision of the design before adding documents.", extra={"reasons": []})
    try:
        return row, compile_ingestion(revision_spec(row), registry)
    except NotRunnable as exc:
        raise ProblemError(409, "Ingestion is not runnable", str(exc), extra={"reasons": exc.reasons}) from exc


def accepted_types(plan: IngestionPlan) -> frozenset[str]:
    """Types the upload source allows and the pipeline's parser reads: anything else is refused at upload."""
    allowed = frozenset(plan.upload.config.get("allowedMimeTypes") or DEFAULT_MIME)
    if plan.parser.component == "parser.http":
        return allowed & frozenset(plan.parser.config.get("mimeTypes") or ())
    return allowed & PDF_TEXT_MIME


def get_kb(session: Session, stack: Stack, vector_node: str, *, create: bool) -> KnowledgeBase | None:
    kb = session.scalar(select(KnowledgeBase).where(KnowledgeBase.stack_id == stack.id, KnowledgeBase.vector_node == vector_node))
    if kb is None and create:
        kb = KnowledgeBase(tenant_id=stack.tenant_id, stack_id=stack.id, vector_node=vector_node, kb_key=uuid.uuid4().hex[:16])
        session.add(kb)
        session.flush()
    return kb


def active_version(session: Session, kb: KnowledgeBase) -> IndexVersion | None:
    if kb.active_version is None:
        return None
    return session.scalar(select(IndexVersion).where(IndexVersion.kb_id == kb.id, IndexVersion.version == kb.active_version))


def enqueue(session: Session, tenant: str, kind: str, payload: dict[str, Any], key: str) -> Job:
    existing = session.scalar(select(Job).where(Job.idempotency_key == key))
    if existing is not None:
        return existing
    job = Job(tenant_id=tenant, kind=kind, payload=payload, idempotency_key=key, status="queued", attempts=0, max_attempts=3)
    session.add(job)
    return job


def add_document(
    session: Session,
    stack: Stack,
    registry: Registry,
    *,
    data: bytes,
    filename: str,
    mime: str,
    principal: str,
    visibility: str,
) -> tuple[Document, bool]:
    """Store the upload and enqueue ingestion in the same transaction (outbox). Idempotent by content hash."""
    row, plan = ingestion_plan(session, stack, registry)
    kb = get_kb(session, stack, plan.vector.qid, create=True)
    assert kb is not None
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    existing = session.scalar(
        select(Document).where(Document.kb_id == kb.id, Document.content_hash == digest, Document.status != "deleted")
    )
    if existing is not None:
        if existing.status == "failed":
            requeue(session, existing)
        return existing, False
    doc = Document(
        tenant_id=stack.tenant_id,
        kb_id=kb.id,
        filename=filename,
        mime=mime,
        size_bytes=len(data),
        content_hash=digest,
        acl=acl_for(visibility, principal),
        status="queued",
        chunk_count=0,
        revision=row.revision,
        created_by=principal,
    )
    session.add(doc)
    session.flush()
    session.add(DocumentBlob(document_id=doc.id, tenant_id=doc.tenant_id, data=data))
    enqueue(session, stack.tenant_id, "ingest", {"documentId": doc.id}, f"ingest:{doc.id}")
    return doc, True


def requeue(session: Session, doc: Document) -> None:
    """Retry a failed ingestion (e.g. after the missing credential was stored). Uses a fresh job."""
    doc.status, doc.error, doc.updated_at = "queued", None, utcnow()
    enqueue(session, doc.tenant_id, "ingest", {"documentId": doc.id}, f"ingest:{doc.id}:retry:{uuid.uuid4().hex}")


def list_documents(session: Session, kb: KnowledgeBase) -> list[Document]:
    return list(
        session.scalars(select(Document).where(Document.kb_id == kb.id, Document.status != "deleted").order_by(Document.created_at.desc()))
    )


def get_document(session: Session, stack: Stack, document_id: str) -> tuple[Document, KnowledgeBase]:
    doc = session.get(Document, document_id)
    kb = session.get(KnowledgeBase, doc.kb_id) if doc else None
    if doc is None or kb is None or kb.stack_id != stack.id or doc.status == "deleted":
        raise ProblemError(404, "Document not found")
    return doc, kb


def _collections(session: Session, kb: KnowledgeBase) -> list[str]:
    return list(
        session.scalars(
            select(IndexVersion.collection).where(IndexVersion.kb_id == kb.id, IndexVersion.status.in_(("building", "published")))
        )
    )


async def delete_document(session: Session, deps: RuntimeDeps, doc: Document, kb: KnowledgeBase) -> None:
    """Remove vectors first, then text; the row stays as a tombstone so audits keep the history."""
    for name in _collections(session, kb):
        await deps.index.delete_document(name, doc.id)
    removed = session.query(ChunkRow).filter(ChunkRow.document_id == doc.id).delete()
    if removed:  # the index versions holding this document's points count them no longer
        for version in session.scalars(
            select(IndexVersion).where(IndexVersion.kb_id == kb.id, IndexVersion.status.in_(("building", "published")))
        ):
            version.chunk_count = max(0, version.chunk_count - removed)
    session.query(DocumentBlob).filter(DocumentBlob.document_id == doc.id).delete()
    doc.status, doc.chunk_count, doc.updated_at = "deleted", 0, utcnow()


async def set_visibility(session: Session, deps: RuntimeDeps, doc: Document, kb: KnowledgeBase, visibility: str) -> None:
    acl = acl_for(visibility, doc.created_by)
    if doc.status == "indexed":
        for name in _collections(session, kb):
            await deps.index.set_acl(name, doc.id, acl)
    doc.acl, doc.updated_at = acl, utcnow()


# ---------------------------------------------------------------- serving adapters (executor protocols)


class DbKnowledge:
    def __init__(self, session: Session, stack: Stack) -> None:
        self.session = session
        self.stack = stack

    def active_index(self, vector_qid: str) -> ActiveIndex | None:
        kb = get_kb(self.session, self.stack, vector_qid, create=False)
        version = active_version(self.session, kb) if kb else None
        release(self.session)  # the vector search comes next
        if kb is None or version is None or version.dimensions is None:
            return None
        return ActiveIndex(alias_name(kb.kb_key), version.fingerprint, version.dimensions)

    def chunks(self, vector_qid: str, ids: list[str], principal: str) -> dict[str, ChunkRecord]:
        kb = get_kb(self.session, self.stack, vector_qid, create=False)
        if kb is None or not ids:
            release(self.session)
            return {}
        rows = self.session.execute(
            select(ChunkRow, Document)
            .join(Document, Document.id == ChunkRow.document_id)
            .where(ChunkRow.id.in_(ids), ChunkRow.kb_id == kb.id, Document.status == "indexed")
        ).all()
        release(self.session)  # the model call comes next
        out: dict[str, ChunkRecord] = {}
        for chunk, doc in rows:
            if EVERYONE in doc.acl or principal in doc.acl:
                out[chunk.id] = ChunkRecord(doc.id, doc.filename, chunk.page, chunk.text)
        return out


class DbMemory:
    """Conversation memory of one owner (ADR-0052): another credential or end user with the same session id reads
    nothing of it."""

    def __init__(self, session: Session, stack: Stack, owner: str | None = None) -> None:
        self.session = session
        self.stack = stack
        self.owner = owner

    def load(self, session_id: str, *, max_messages: int, ttl_seconds: int) -> list[ChatMessage]:
        since = utcnow() - timedelta(seconds=ttl_seconds)
        rows = list(
            self.session.scalars(
                select(SessionTurn)
                .where(
                    SessionTurn.stack_id == self.stack.id,
                    SessionTurn.session_id == session_id,
                    SessionTurn.created_at >= since,
                    SessionTurn.owner == self.owner,
                )
                .order_by(SessionTurn.created_at.desc())
                .limit(max_messages)
            )
        )
        release(self.session)
        return [ChatMessage("assistant" if r.role == "assistant" else "user", r.content) for r in reversed(rows)]

    def append(self, session_id: str, messages: list[ChatMessage]) -> None:
        for m in messages:
            self.session.add(
                SessionTurn(
                    tenant_id=self.stack.tenant_id,
                    stack_id=self.stack.id,
                    session_id=session_id,
                    role=m.role,
                    content=m.content,
                    owner=self.owner,
                )
            )


# ---------------------------------------------------------------- jobs


async def _embed_all(deps: RuntimeDeps, session: Session, tenant: str, plan: IngestionPlan, texts: list[str]) -> list[list[float]]:
    cfg = plan.embedder.config
    provider = deps.provider_factory(embedding_kind(cfg), cfg, plan.embedder.credential_refs, make_lookup(session, tenant, deps.cipher))
    batch = int(plan.indexer.config.get("batchSize") or 64)
    vectors: list[list[float]] = []
    for i in range(0, len(texts), batch):
        vectors += await provider.embed(str(cfg["modelId"]), texts[i : i + batch], dimensions=cfg.get("dimensions"), timeout_s=60)
    if len(vectors) != len(texts) or len({len(v) for v in vectors}) > 1:
        raise RuntimeFailure(ErrorCode.internal, "embedding provider returned an inconsistent batch")
    return vectors


async def _parse(session: Session, deps: RuntimeDeps, tenant: str, plan: IngestionPlan, doc: Document, data: bytes) -> tuple[Parsed, str]:
    if plan.parser.component != "parser.http":
        return parse_document(data, doc.mime, max_pages=int(plan.parser.config.get("maxPages") or 500)), PARSER_VERSION
    service = deps.parser_factory(plan.parser.config, plan.parser.credential_refs, make_lookup(session, tenant, deps.cipher))
    result = await service.parse(data, doc.mime, doc.filename)
    # Sizes and timing only: never the content (ADR-0033).
    log.info(
        "parser service document=%s parser=%s pages=%d duration_ms=%d", doc.id, result.parser, len(result.parsed.pages), result.duration_ms
    )
    return result.parsed, f"http:{result.parser}"


async def _parse_and_chunk(
    session: Session, deps: RuntimeDeps, tenant: str, plan: IngestionPlan, doc: Document, kb: KnowledgeBase
) -> tuple[Parsed, str, list[ChunkRow]]:
    """Parse the stored original with the plan's parser and chunk it with its chunker (in memory, nothing written)."""
    blob = session.get(DocumentBlob, doc.id)
    if blob is None:
        raise RuntimeFailure(ErrorCode.not_found, "uploaded content is missing", retryable=False)
    parsed, parser_version = await _parse(session, deps, tenant, plan, doc, blob.data)
    behaviour = CHUNKER_VERSIONS.get(plan.chunker.version)
    if behaviour is None:
        raise RuntimeFailure(ErrorCode.unsupported, f"no chunker for chunker.recursive@{plan.chunker.version}", retryable=False)
    chunks = chunk_pages(
        parsed.pages,
        chunk_size=int(plan.chunker.config.get("chunkSize") or 512),
        overlap=int(plan.chunker.config.get("overlap") or 64),
        namespace=doc.id,
        keep_headings=behaviour == "recursive@2",
    )
    if not chunks:
        raise RuntimeFailure(ErrorCode.unsupported, "no text could be extracted from this document", retryable=False)
    rows = [
        ChunkRow(
            id=c.id,
            tenant_id=doc.tenant_id,
            document_id=doc.id,
            kb_id=kb.id,
            ordinal=c.ordinal,
            page=c.page,
            start=c.start,
            end=c.end,
            text=c.text,
        )
        for c in chunks
    ]
    return parsed, parser_version, rows


def ingestion_signature(plan: IngestionPlan) -> str:
    """What decides a document's chunks: the parser and the chunker, each with its version and settings (M2-F2).
    Credentials and the embedder are not part of it (the embedder has its own fingerprint)."""
    parts = [[n.component, n.version, n.config] for n in (plan.parser, plan.chunker)]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def stale_documents(session: Session, registry: Registry, stack: Stack, kb: KnowledgeBase, current: IngestionPlan) -> int:
    """Indexed documents whose revision parsed or chunked them differently from `current` (a reindex re-chunks them)."""
    want = ingestion_signature(current)
    revisions = session.execute(
        select(Document.revision, func.count()).where(Document.kb_id == kb.id, Document.status == "indexed").group_by(Document.revision)
    ).all()
    stale = 0
    for number, count in revisions:
        rev = session.scalar(select(StackRevision).where(StackRevision.stack_id == stack.id, StackRevision.revision == number))
        try:
            same = rev is not None and ingestion_signature(compile_ingestion(revision_spec(rev), registry)) == want
        except NotRunnable:
            same = False
        stale += 0 if same else int(count)
    return stale


def reindex_pending(session: Session, kb: KnowledgeBase) -> bool:
    """A reindex of this knowledge base is queued or running: documents must not change under it."""
    jobs = session.scalars(select(Job).where(Job.kind == "reindex", Job.status.in_(("queued", "running")))).all()
    return any(j.payload.get("kbId") == kb.id for j in jobs)


def ensure_not_reindexing(session: Session, kb: KnowledgeBase | None) -> None:
    if kb is not None and reindex_pending(session, kb):
        raise ProblemError(409, "Reindex in progress", "The knowledge base is being reindexed; try again when it finishes.")


def _payload(doc: Document, kb: KnowledgeBase, chunk: ChunkRow) -> dict[str, Any]:
    # Only identifiers and ACL in the vector store; the text stays in the database (verified at query time).
    return {"document_id": doc.id, "kb_id": kb.id, "acl": list(doc.acl), "page": chunk.page, "ordinal": chunk.ordinal}


async def run_ingest(session: Session, deps: RuntimeDeps, registry: Registry, payload: dict[str, Any]) -> None:
    doc = session.get(Document, payload["documentId"])
    if doc is None or doc.status == "deleted":
        return
    kb = session.get(KnowledgeBase, doc.kb_id)
    stack = session.get(Stack, kb.stack_id) if kb else None
    rev = (
        session.scalar(select(StackRevision).where(StackRevision.stack_id == stack.id, StackRevision.revision == doc.revision))
        if stack
        else None
    )
    if kb is None or stack is None or rev is None:
        raise RuntimeFailure(ErrorCode.not_found, "knowledge base or revision no longer exists", retryable=False)
    try:
        plan = compile_ingestion(revision_spec(rev), registry)
    except NotRunnable as exc:
        raise RuntimeFailure(ErrorCode.unsupported, str(exc)[:400], retryable=False) from exc
    doc.status = "processing"
    session.commit()

    parsed, parser_version, rows = await _parse_and_chunk(session, deps, stack.tenant_id, plan, doc, kb)
    fingerprint = embedding_fingerprint(plan.embedder.config)
    version = active_version(session, kb)
    if version is not None and version.fingerprint != fingerprint:
        raise RuntimeFailure(
            ErrorCode.invalid_input, "the embedding model differs from the published index: reindex the knowledge base", retryable=False
        )
    # Every network call (parser service, embeddings, the vector store) happens before the first write of this
    # transaction: on SQLite a write holds the database lock until commit, and an upload waiting behind a slow call
    # failed with "database is locked". The vector upsert is idempotent (chunk ids derive from the document), and the
    # query path only serves chunks the database holds, so a failure between the two stores is repaired by the retry.
    vectors = await _embed_all(deps, session, stack.tenant_id, plan, [r.text for r in rows])
    dimensions = len(vectors[0])
    if version is None:
        version = session.scalar(
            select(IndexVersion).where(
                IndexVersion.kb_id == kb.id, IndexVersion.status == "building", IndexVersion.fingerprint == fingerprint
            )
        )
    number = (
        version.version if version else (session.scalar(select(func.max(IndexVersion.version)).where(IndexVersion.kb_id == kb.id)) or 0) + 1
    )
    collection = version.collection if version else collection_name(kb.kb_key, number)
    await deps.index.ensure_collection(collection, dimensions)
    points = [(r.id, v, _payload(doc, kb, r)) for r, v in zip(rows, vectors, strict=True)]
    await deps.index.upsert(collection, points, texts=[r.text for r in rows])
    publish = version is None or version.status == "building"
    if publish:
        await deps.index.publish(alias_name(kb.kb_key), collection)

    replaced = session.query(ChunkRow).filter(ChunkRow.document_id == doc.id).delete()
    session.add_all(rows)
    if version is None:
        version = IndexVersion(
            tenant_id=kb.tenant_id,
            kb_id=kb.id,
            version=number,
            collection=collection,
            fingerprint=fingerprint,
            status="building",
            chunk_count=0,
        )
        session.add(version)
    version.dimensions = dimensions
    version.chunk_count = max(0, version.chunk_count - replaced) + len(rows)
    if publish:
        version.status, version.published_at = "published", utcnow()
        kb.active_version = version.version
    doc.status, doc.error, doc.warning, doc.pages, doc.chunk_count = "indexed", None, parsed.warning, parsed.total_pages, len(rows)
    doc.parser_version, doc.updated_at = parser_version, utcnow()
    session.commit()
    log.info("ingested document=%s chunks=%d version=%d", doc.id, len(rows), version.version)


async def run_reindex(session: Session, deps: RuntimeDeps, registry: Registry, payload: dict[str, Any]) -> None:
    """Rebuild the index from the stored originals with the latest saved revision (M2-F2): parse and chunk every indexed
    document again, embed into a new collection, then swap the alias. Network calls come first and database writes
    last; any failure before the commit leaves the published index and its chunks as they were."""
    kb = session.get(KnowledgeBase, payload["kbId"])
    stack = session.get(Stack, kb.stack_id) if kb else None
    if kb is None or stack is None:
        return
    row = latest_revision(session, stack)
    if row is None:
        raise RuntimeFailure(ErrorCode.not_found, "no revision", retryable=False)
    try:
        plan = compile_ingestion(revision_spec(row), registry)
    except NotRunnable as exc:
        raise RuntimeFailure(ErrorCode.unsupported, str(exc)[:400], retryable=False) from exc
    if plan.vector.qid != kb.vector_node:
        raise RuntimeFailure(ErrorCode.invalid_input, "the vector index node changed; documents must be uploaded again", retryable=False)
    busy = session.scalar(
        select(func.count()).select_from(Document).where(Document.kb_id == kb.id, Document.status.in_(("queued", "processing")))
    )
    if busy:  # their chunks would go to the collection this reindex replaces
        raise RuntimeFailure(ErrorCode.unavailable, f"{busy} document(s) are still being ingested", retryable=True)
    number = (session.scalar(select(func.max(IndexVersion.version)).where(IndexVersion.kb_id == kb.id)) or 0) + 1
    new = IndexVersion(
        tenant_id=kb.tenant_id,
        kb_id=kb.id,
        version=number,
        collection=collection_name(kb.kb_key, number),
        fingerprint=embedding_fingerprint(plan.embedder.config),
        status="building",
        chunk_count=0,
    )
    session.add(new)
    session.commit()
    indexed = select(Document).where(Document.kb_id == kb.id, Document.status == "indexed")
    docs = list(session.scalars(indexed.order_by(Document.created_at, Document.id)))
    snapshot = {d.id: (d.status, tuple(d.acl)) for d in docs}
    old = active_version(session, kb)
    published = False
    try:
        built: list[tuple[Document, Parsed, str, list[ChunkRow]]] = []
        for d in docs:
            try:
                parsed, parser_version, rows = await _parse_and_chunk(session, deps, stack.tenant_id, plan, d, kb)
            except RuntimeFailure as exc:
                raise RuntimeFailure(exc.code, f"{d.filename}: {exc.message}"[:400], retryable=exc.retryable) from exc
            built.append((d, parsed, parser_version, rows))
        pairs = [(c, d) for d, _, _, rows in built for c in rows]
        dimensions: int | None = None
        if pairs:
            vectors = await _embed_all(deps, session, stack.tenant_id, plan, [c.text for c, _ in pairs])
            dimensions = len(vectors[0])
            await deps.index.ensure_collection(new.collection, dimensions)
            points = [(c.id, v, _payload(d, kb, c)) for (c, d), v in zip(pairs, vectors, strict=True)]
            await deps.index.upsert(new.collection, points, texts=[c.text for c, _ in pairs])
        session.expire_all()  # read the documents again: none may have changed while this ran (drops unflushed edits)
        now = {d.id: (d.status, tuple(d.acl)) for d in session.scalars(select(Document).where(Document.id.in_(snapshot)))}
        if now != snapshot:
            raise RuntimeFailure(ErrorCode.unavailable, "documents changed during the reindex; it will run again", retryable=True)
        if pairs:
            await deps.index.publish(alias_name(kb.kb_key), new.collection)
            published = True
        # Database writes, one transaction: chunks, documents, index versions.
        new = session.get(IndexVersion, new.id) or new
        new.dimensions = dimensions
        for d, parsed, parser_version, rows in built:
            doc = session.get(Document, d.id)
            assert doc is not None
            session.query(ChunkRow).filter(ChunkRow.document_id == doc.id).delete()
            session.add_all(rows)
            doc.pages, doc.chunk_count, doc.warning, doc.parser_version = parsed.total_pages, len(rows), parsed.warning, parser_version
            doc.revision, doc.updated_at = row.revision, utcnow()
        old = active_version(session, kb)
        if pairs:
            new.status, new.published_at, new.chunk_count = "published", utcnow(), len(pairs)
            kb.active_version = number
        else:
            new.status = "superseded"
            kb.active_version = None
        if old is not None and old.version != number:
            old.status = "superseded"
        session.commit()
        log.info("reindexed kb=%s documents=%d chunks=%d version=%d revision=%d", kb.id, len(built), len(pairs), number, row.revision)
        if old is not None and old.version != number:
            await deps.index.drop(old.collection)
    except Exception:
        session.rollback()
        if published and old is not None:  # the alias moved but the database did not: point it back
            await deps.index.publish(alias_name(kb.kb_key), old.collection)
        failed = session.get(IndexVersion, new.id)
        if failed is not None:
            failed.status = "failed"
            session.commit()
        await deps.index.drop(new.collection)
        raise


def mark_document(session: Session, payload: dict[str, Any], status: str, message: str) -> None:
    doc = session.get(Document, payload.get("documentId", ""))
    if doc is not None and doc.status != "deleted":
        doc.status, doc.error, doc.updated_at = status, message[:500], utcnow()
