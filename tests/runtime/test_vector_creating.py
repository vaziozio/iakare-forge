"""A collection another worker is still creating: Qdrant lists it, but answers a read with 500 for a moment."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from qdrant_client.http.exceptions import UnexpectedResponse

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime import vector
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.vector import QdrantIndex


class _Creating:
    """Answers the reads with these statuses in order, then with a collection of 4 dimensions."""

    def __init__(self, *statuses: int, exists: bool = True) -> None:
        self.statuses, self.exists, self.reads = list(statuses), exists, 0

    async def collection_exists(self, name: str) -> bool:
        return self.exists

    async def create_collection(self, name: str, **kwargs: Any) -> None:
        raise UnexpectedResponse(409, "Conflict", b"", httpx.Headers())

    async def create_payload_index(self, name: str, **kwargs: Any) -> None:
        pass

    async def get_collection(self, name: str) -> Any:
        self.reads += 1
        if self.statuses:
            raise UnexpectedResponse(self.statuses.pop(0), "", b"0 of 0 read operations failed", httpx.Headers())
        return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(vectors=SimpleNamespace(size=4))))


def _ensure(client: _Creating, dimensions: int = 4) -> None:
    asyncio.run(QdrantIndex("http://unused", client=client).ensure_collection("c", dimensions))  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _no_waits(monkeypatch):
    monkeypatch.setattr(vector, "CREATING_WAITS_S", (0.0, 0.0, 0.0))


@pytest.mark.parametrize("exists", [True, False], ids=["seen by the check", "lost the creation race"])
def test_the_read_is_repeated_until_the_collection_is_ready(exists):
    client = _Creating(500, 500, exists=exists)
    _ensure(client)
    assert client.reads == 3


def test_a_lasting_failure_is_still_reported():
    client = _Creating(*[500] * 10)
    with pytest.raises(RuntimeFailure) as exc:
        _ensure(client)
    assert exc.value.code == ErrorCode.unavailable and client.reads == 4


def test_a_refusal_is_not_repeated():
    client = _Creating(403)
    with pytest.raises(RuntimeFailure) as exc:
        _ensure(client)
    assert exc.value.code == ErrorCode.forbidden and client.reads == 1


def test_other_dimensions_are_still_refused_after_the_wait():
    with pytest.raises(RuntimeFailure, match="reindex required"):
        _ensure(_Creating(500), dimensions=8)
