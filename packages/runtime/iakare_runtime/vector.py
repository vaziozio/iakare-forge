"""Qdrant index with versioned collections behind an alias and mandatory ACL filtering (spec 11).

New collections also hold a lexical (BM25) sparse vector per point, for hybrid retrieval (ADR-0038). A collection built
before that has none: it still serves dense retrieval, and hybrid retrieval asks for a reindex."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime import lexical
from iakare_runtime.errors import RuntimeFailure, from_http_status

EVERYONE = "*"


@dataclass(frozen=True)
class Hit:
    id: str
    score: float  # cosine similarity from Qdrant; not comparable across engines without calibration
    payload: dict[str, Any]
    vector: list[float] | None = None  # the dense vector, when asked for (MMR)


def alias_name(kb_key: str) -> str:
    return f"ik_{kb_key}"


def collection_name(kb_key: str, version: int) -> str:
    return f"ik_{kb_key}_v{version}"


# Waits between reads of a collection that another worker is still creating (about 1.5 s in all).
CREATING_WAITS_S = (0.05, 0.1, 0.2, 0.4, 0.8)


class QdrantIndex:
    def __init__(self, url: str, api_key: str | None = None, *, timeout_s: int = 30, client: AsyncQdrantClient | None = None) -> None:
        self._client = client or AsyncQdrantClient(url=url, api_key=api_key, timeout=timeout_s)
        self._lexical: dict[str, tuple[bool, float]] = {}  # collection or alias -> (has sparse vectors, checked at)

    async def _call(self, coro: Any) -> Any:
        try:
            return await coro
        except UnexpectedResponse as exc:
            raise from_http_status(exc.status_code or 500, "qdrant") from None
        except ResponseHandlingException:
            raise RuntimeFailure(ErrorCode.unavailable, "qdrant: not reachable") from None

    async def healthy(self) -> bool:
        try:
            await self._call(self._client.get_collections())
        except RuntimeFailure:
            return False
        return True

    async def _describe_new(self, name: str) -> Any:
        """The collection, which another worker may be creating right now: until its shards exist, Qdrant lists it but
        answers a read of it with 500 ("0 of 0 read operations failed")."""
        for wait in CREATING_WAITS_S:
            try:
                return await self._call(self._client.get_collection(name))
            except RuntimeFailure as exc:
                if (exc.provider_status or 0) < 500:
                    raise
            await asyncio.sleep(wait)
        return await self._call(self._client.get_collection(name))

    async def _check_dimensions(self, name: str, dimensions: int) -> None:
        info = await self._describe_new(name)
        size = info.config.params.vectors.size
        if size != dimensions:
            raise RuntimeFailure(ErrorCode.invalid_input, f"index has {size} dimensions, embeddings have {dimensions}: reindex required")

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        if await self._call(self._client.collection_exists(name)):
            await self._check_dimensions(name, dimensions)
            return
        try:
            await self._client.create_collection(
                name,
                vectors_config=models.VectorParams(size=dimensions, distance=models.Distance.COSINE),
                # BM25 weights from lexical.document_vector; the server applies IDF over the collection.
                sparse_vectors_config={lexical.SPARSE_NAME: models.SparseVectorParams(modifier=models.Modifier.IDF)},
            )
        except UnexpectedResponse as exc:
            if exc.status_code != 409:
                raise from_http_status(exc.status_code or 500, "qdrant") from None
            # Another worker loop created it between the check and the create (concurrent ingestion, ADR-0042).
            await self._check_dimensions(name, dimensions)
        except ResponseHandlingException:
            raise RuntimeFailure(ErrorCode.unavailable, "qdrant: not reachable") from None
        for field in ("acl", "document_id"):
            await self._call(self._client.create_payload_index(name, field_name=field, field_schema=models.PayloadSchemaType.KEYWORD))

    async def has_lexical(self, name: str, *, max_age_s: float = 30.0) -> bool:
        """Whether the collection (or the collection an alias points to) has the lexical sparse vector."""
        cached = self._lexical.get(name)
        if cached is not None and time.monotonic() - cached[1] < max_age_s:
            return cached[0]
        info = await self._call(self._client.get_collection(name))
        sparse = info.config.params.sparse_vectors or {}
        found = lexical.SPARSE_NAME in sparse
        self._lexical[name] = (found, time.monotonic())
        return found

    async def upsert(self, name: str, points: list[tuple[str, list[float], dict[str, Any]]], texts: list[str] | None = None) -> None:
        """With `texts` (one per point) and a collection that has the lexical vector, each point also gets its BM25
        sparse vector."""
        sparse = texts is not None and await self.has_lexical(name, max_age_s=0)
        structs = []
        for i, (pid, vec, payload) in enumerate(points):
            vector: Any = vec
            if sparse and texts is not None:
                indices, values = lexical.document_vector(texts[i])
                vector = {"": vec, lexical.SPARSE_NAME: models.SparseVector(indices=indices, values=values)}
            structs.append(models.PointStruct(id=pid, vector=vector, payload=payload))
        await self._call(self._client.upsert(name, points=structs, wait=True))

    async def publish(self, alias: str, collection: str) -> None:
        """Atomically point the alias at a fully built collection (alias actions are atomic per Qdrant docs)."""
        ops: list[Any] = []
        aliases = await self._call(self._client.get_aliases())
        if any(a.alias_name == alias for a in aliases.aliases):
            ops.append(models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=alias)))
        ops.append(models.CreateAliasOperation(create_alias=models.CreateAlias(collection_name=collection, alias_name=alias)))
        await self._call(self._client.update_collection_aliases(change_aliases_operations=ops))

    async def query(self, alias: str, vector: list[float], *, top_k: int, principal: str) -> list[Hit]:
        # ACL is not optional: a point is returned only if its ACL names the principal or everyone.
        acl = models.Filter(must=[models.FieldCondition(key="acl", match=models.MatchAny(any=[principal, EVERYONE]))])
        resp = await self._call(self._client.query_points(alias, query=vector, query_filter=acl, limit=top_k, with_payload=True))
        return [Hit(str(p.id), float(p.score), dict(p.payload or {})) for p in resp.points]

    async def query_hybrid(
        self, alias: str, vector: list[float], text: str, *, limit: int, principal: str, with_vectors: bool = False
    ) -> list[Hit]:
        """Dense and lexical candidates fused by reciprocal rank (RRF, done by Qdrant). The ACL filter applies to both
        candidate lists and to the fused result. Scores are RRF scores, not similarities."""
        if not await self.has_lexical(alias):
            raise RuntimeFailure(
                ErrorCode.invalid_input, "this index has no lexical vectors (built before hybrid retrieval): reindex the knowledge base"
            )
        acl = models.Filter(must=[models.FieldCondition(key="acl", match=models.MatchAny(any=[principal, EVERYONE]))])
        indices, values = lexical.query_vector(text)
        prefetch = [models.Prefetch(query=vector, filter=acl, limit=limit)]
        if indices:  # a question of stop words only has no lexical side
            prefetch.append(
                models.Prefetch(
                    query=models.SparseVector(indices=indices, values=values), using=lexical.SPARSE_NAME, filter=acl, limit=limit
                )
            )
        resp = await self._call(
            self._client.query_points(
                alias,
                prefetch=prefetch,
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=acl,
                limit=limit,
                with_payload=True,
                with_vectors=[""] if with_vectors else False,
            )
        )
        return [Hit(str(p.id), float(p.score), dict(p.payload or {}), _dense(p.vector) if with_vectors else None) for p in resp.points]

    def _doc_filter(self, document_id: str) -> models.FilterSelector:
        return models.FilterSelector(
            filter=models.Filter(must=[models.FieldCondition(key="document_id", match=models.MatchValue(value=document_id))])
        )

    async def delete_document(self, name: str, document_id: str) -> None:
        await self._call(self._client.delete(name, points_selector=self._doc_filter(document_id), wait=True))

    async def set_acl(self, name: str, document_id: str, acl: list[str]) -> None:
        await self._call(self._client.set_payload(name, payload={"acl": acl}, points=self._doc_filter(document_id), wait=True))

    async def drop(self, name: str) -> None:
        if await self._call(self._client.collection_exists(name)):
            await self._call(self._client.delete_collection(name))

    async def close(self) -> None:
        await self._client.close()


def _dense(vector: Any) -> list[float] | None:
    """The unnamed dense vector of a returned point (a plain list, or a dict keyed by vector name)."""
    if isinstance(vector, dict):
        vector = vector.get("")
    return [float(x) for x in vector] if isinstance(vector, list) else None
