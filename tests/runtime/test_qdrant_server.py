"""Against a real Qdrant server (opt-in): IAKARE_TEST_QDRANT_URL=http://127.0.0.1:6333 pytest -m qdrant."""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

from iakare_runtime.vector import QdrantIndex, alias_name, collection_name

URL = os.environ.get("IAKARE_TEST_QDRANT_URL")
pytestmark = [pytest.mark.qdrant, pytest.mark.skipif(not URL, reason="IAKARE_TEST_QDRANT_URL not set")]


def test_acl_filter_alias_swap_and_cleanup_on_server():
    async def scenario() -> None:
        index = QdrantIndex(URL or "")
        key = "t" + uuid.uuid4().hex[:10]
        v1, v2, alias = collection_name(key, 1), collection_name(key, 2), alias_name(key)
        try:
            assert await index.healthy()
            await index.ensure_collection(v1, 4)
            pub, priv = str(uuid.uuid4()), str(uuid.uuid4())
            await index.upsert(
                v1,
                [(pub, [1, 0, 0, 0], {"acl": ["*"], "document_id": "d1"}), (priv, [1, 0.1, 0, 0], {"acl": ["bob"], "document_id": "d2"})],
            )
            await index.publish(alias, v1)
            assert {h.id for h in await index.query(alias, [1, 0, 0, 0], top_k=10, principal="alice")} == {pub}
            assert {h.id for h in await index.query(alias, [1, 0, 0, 0], top_k=10, principal="bob")} == {pub, priv}
            await index.set_acl(v1, "d2", ["alice"])
            assert len(await index.query(alias, [1, 0, 0, 0], top_k=10, principal="alice")) == 2
            await index.ensure_collection(v2, 4)
            await index.publish(alias, v2)  # atomic swap to an empty collection
            assert await index.query(alias, [1, 0, 0, 0], top_k=10, principal="alice") == []
        finally:
            await index.drop(v1)
            await index.drop(v2)
            await index.close()

    asyncio.run(scenario())


def test_concurrent_ingestion_loops_create_the_collection_once():
    """ADR-0042: two worker loops ingesting the first documents of a design race to create its collection; the loser
    gets 409 from Qdrant and must carry on (found by the 2,000-document volume run)."""

    async def scenario() -> None:
        index = QdrantIndex(URL or "")
        name = collection_name("t" + uuid.uuid4().hex[:10], 1)
        try:
            await asyncio.gather(*(index.ensure_collection(name, 4) for _ in range(8)))
            assert await index.has_lexical(name)
        finally:
            await index.drop(name)

    asyncio.run(scenario())
