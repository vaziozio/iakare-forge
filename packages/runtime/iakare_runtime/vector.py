"""Qdrant index with versioned collections behind an alias and mandatory ACL filtering (spec 11)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, from_http_status

EVERYONE = "*"


@dataclass(frozen=True)
class Hit:
    id: str
    score: float  # cosine similarity from Qdrant; not comparable across engines without calibration
    payload: dict[str, Any]


def alias_name(kb_key: str) -> str:
    return f"ik_{kb_key}"


def collection_name(kb_key: str, version: int) -> str:
    return f"ik_{kb_key}_v{version}"


class QdrantIndex:
    def __init__(self, url: str, api_key: str | None = None, *, timeout_s: int = 30, client: AsyncQdrantClient | None = None) -> None:
        self._client = client or AsyncQdrantClient(url=url, api_key=api_key, timeout=timeout_s)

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

    async def ensure_collection(self, name: str, dimensions: int) -> None:
        if await self._call(self._client.collection_exists(name)):
            info = await self._call(self._client.get_collection(name))
            size = info.config.params.vectors.size
            if size != dimensions:
                raise RuntimeFailure(
                    ErrorCode.invalid_input, f"index has {size} dimensions, embeddings have {dimensions}: reindex required"
                )
            return
        await self._call(
            self._client.create_collection(name, vectors_config=models.VectorParams(size=dimensions, distance=models.Distance.COSINE))
        )
        for field in ("acl", "document_id"):
            await self._call(self._client.create_payload_index(name, field_name=field, field_schema=models.PayloadSchemaType.KEYWORD))

    async def upsert(self, name: str, points: list[tuple[str, list[float], dict[str, Any]]]) -> None:
        await self._call(
            self._client.upsert(
                name, points=[models.PointStruct(id=pid, vector=vec, payload=payload) for pid, vec, payload in points], wait=True
            )
        )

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
