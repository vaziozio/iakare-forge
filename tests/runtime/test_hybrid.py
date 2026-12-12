"""Hybrid retrieval (ADR-0038): BM25 sparse vectors, RRF fusion in Qdrant, cross-encoder reranking and MMR."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest
from qdrant_client import AsyncQdrantClient

from iakare_core.ir.models import Edge, Endpoint, Node
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime import lexical, rag
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import ChunkRecord, NotRunnable, compile_serving, invoke
from iakare_runtime.factory import embedding_fingerprint, reranker_for
from iakare_runtime.rerank import TeiReranker
from iakare_runtime.vector import EVERYONE, QdrantIndex
from tests.runtime.fakes import FakeProvider, embed_text, runnable_stack
from tests.runtime.test_executor import MemKnowledge

# ---------------------------------------------------------------- lexical vectors


def test_terms_fold_accents_keep_numbers_and_drop_stop_words():
    assert lexical.terms("Quantas TENTATIVAS de entrega vocês fazem? São 3.") == ["quantas", "tentativas", "entrega", "fazem", "3"]
    assert lexical.terms("ENTREGA") == lexical.terms("entrega") and lexical.term_index("entrega") == 3363872694  # stable value


def test_bm25_weights_saturate_and_a_query_weighs_each_term_once():
    idx, val = lexical.document_vector("pix pix pix pix desconto")
    weights = dict(zip(idx, val, strict=True))
    assert weights[lexical.term_index("pix")] > weights[lexical.term_index("desconto")]
    assert weights[lexical.term_index("pix")] < 4 * weights[lexical.term_index("desconto")]  # saturation, not linear
    q_idx, q_val = lexical.query_vector("pix pix desconto")
    assert sorted(q_idx) == q_idx and q_val == [1.0, 1.0]
    assert lexical.document_vector("de a o") == ([], [])


# ---------------------------------------------------------------- MMR


def test_mmr_drops_a_near_duplicate_and_lambda_one_keeps_relevance_order():
    vectors: list[list[float] | None] = [[1.0, 0.0], [0.99, 0.01], [0.0, 1.0]]
    relevance = [0.9, 0.85, 0.6]
    assert rag.mmr(relevance, vectors, 2, 0.5) == [0, 2]
    assert rag.mmr(relevance, vectors, 2, 1.0) == [0, 1]
    assert rag.mmr([], [], 3, 0.7) == []


# ---------------------------------------------------------------- serving with hybrid retrieval

DOCS = {
    "delivery": ("A loja faz até 3 tentativas de entrega antes de devolver o pedido.", [EVERYONE]),
    "payment": ("Pagamento por Pix tem desconto de 5 por cento.", [EVERYONE]),
    "secret": ("Tentativas de entrega do cliente Bob: endereço sigiloso.", ["bob"]),
    "returns": ("Trocas em até 30 dias corridos após a entrega.", [EVERYONE]),
}


def hybrid_stack(*, reranker: bool = False, **config: Any) -> Any:
    spec = runnable_stack()
    for node in spec.nodes:
        if node.componentRef.startswith("retrieval."):
            node.componentRef = "retrieval.hybrid@0.1.0"
            node.config.update(config)
            retriever = node.id
    if reranker:
        spec.nodes.append(
            Node(
                id="rerank",
                componentRef="reranker.tei@0.1.0",
                deploymentMode="local",
                config={"baseUrl": "http://127.0.0.1:8093", "modelId": "test-reranker"},
            )
        )
        spec.edges.append(
            Edge(
                id="e-rerank",
                source=Endpoint(node="rerank", port="reranker"),
                target=Endpoint(node=retriever, port="reranker"),
                kind="dependency",
            )
        )
    return spec


async def _indexed(*, lexical_vectors: bool = True) -> tuple[QdrantIndex, dict[str, Any]]:
    index = QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    if lexical_vectors:
        await index.ensure_collection("h_v1", len(embed_text("x")))
    else:  # a collection built before ADR-0038: dense vector only
        from qdrant_client import models

        await index._client.create_collection("h_v1", vectors_config=models.VectorParams(size=len(embed_text("x")), distance="Cosine"))
    data, points, texts = {}, [], []
    for doc, (text, acl) in DOCS.items():
        cid = str(uuid.uuid4())
        data[cid] = (ChunkRecord(doc, f"{doc}.txt", 1, text), acl)
        points.append((cid, embed_text(text), {"acl": acl, "document_id": doc}))
        texts.append(text)
    await index.upsert("h_v1", points, texts=texts)
    await index.publish("halias", "h_v1")
    return index, data


class FakeReranker:
    """TEST-ONLY: scores a passage by whether it mentions 'Pix'; records what it was sent."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    async def rerank(self, query: str, texts: list[str], *, timeout_s: float | None = None) -> list[float]:
        self.calls.append((query, texts))
        return [1.0 if "Pix" in t else 0.0 for t in texts]


def _run(plan: Any, question: str, principal: str, index: Any, data: Any, reranker: Any = None) -> Any:
    provider = FakeProvider()
    knowledge = MemKnowledge("halias", embedding_fingerprint(plan.embedder.config), data)
    return invoke(
        plan,
        question,
        principal=principal,
        session_id=None,
        model_provider=provider,
        embed_provider=provider,
        retriever=index,
        knowledge=knowledge,
        memory=None,
        reranker=reranker,
    )


def test_hybrid_retrieval_fuses_dense_and_lexical_and_keeps_the_acl(registry):
    plan = compile_serving(hybrid_stack(topK=2, candidates=4), registry)
    assert plan.retrieval and plan.retrieval.component == "retrieval.hybrid" and plan.reranker is None

    async def scenario() -> None:
        index, data = await _indexed()
        res = await _run(plan, "Quantas tentativas de entrega?", "alice", index, data)
        docs = [r["documentId"] for r in res.retrieved]
        assert docs[0] == "delivery" and "secret" not in docs and len(docs) == 2
        span = next(s for s in res.spans if s.name == "retrieve")
        assert span.attributes["mode"] == "hybrid" and span.attributes["candidates"] == 4
        bob = await _run(plan, "Quantas tentativas de entrega?", "bob", index, data)
        assert "secret" in [r["documentId"] for r in bob.retrieved]

    asyncio.run(scenario())


def test_an_index_without_lexical_vectors_asks_for_a_reindex(registry):
    plan = compile_serving(hybrid_stack(), registry)

    async def scenario() -> None:
        index, data = await _indexed(lexical_vectors=False)
        with pytest.raises(RuntimeFailure) as exc:
            await _run(plan, "tentativas de entrega", "alice", index, data)
        assert exc.value.code == ErrorCode.invalid_input and "reindex" in exc.value.message
        # Dense retrieval still works on it.
        dense = compile_serving(runnable_stack(), registry)
        res = await _run(dense, "tentativas de entrega", "alice", index, data)
        assert res.retrieved

    asyncio.run(scenario())


def test_the_reranker_reorders_the_pool_and_mmr_runs_on_its_scores(registry):
    plan = compile_serving(hybrid_stack(reranker=True, topK=1, candidates=4, mmr=True), registry)
    assert plan.reranker is not None and plan.reranker.qid == "rerank"

    async def scenario() -> None:
        index, data = await _indexed()
        reranker = FakeReranker()
        res = await _run(plan, "Quantas tentativas de entrega?", "alice", index, data, reranker)
        assert [r["documentId"] for r in res.retrieved] == ["payment"]  # the reranker's pick, not the fusion's
        query, texts = reranker.calls[0]
        assert query == "Quantas tentativas de entrega?" and len(texts) == 3 and not any("Bob" in t for t in texts)
        span = next(s for s in res.spans if s.name == "rerank")
        assert span.node == "rerank" and span.attributes["passages"] == 3 and span.attributes["model"] == "test-reranker"
        with pytest.raises(RuntimeFailure) as exc:  # wired in the design but not provided: never silently skipped
            await _run(plan, "tentativas", "alice", index, data, None)
        assert exc.value.code == ErrorCode.unavailable

    asyncio.run(scenario())


def test_a_reranker_needs_its_endpoint_and_model(registry):
    spec = hybrid_stack(reranker=True)
    next(n for n in spec.nodes if n.id == "rerank").config = {}
    with pytest.raises(NotRunnable) as exc:
        compile_serving(spec, registry)
    reasons = " | ".join(r["reason"] for r in exc.value.reasons)
    assert "'baseUrl' is not set" in reasons and "'modelId' is not set" in reasons


# ---------------------------------------------------------------- TEI client


def _tei(handler: Any) -> TeiReranker:
    return TeiReranker(
        "http://127.0.0.1:8093", allow_private_endpoints=True, allowed_ports=frozenset({8093}), transport=httpx.MockTransport(handler)
    )


def test_tei_client_sends_the_documented_request_and_maps_scores_by_index():
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rerank"
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=[{"index": 1, "score": 0.9}, {"index": 0, "score": 0.1}])

    scores = asyncio.run(_tei(handler).rerank("q", ["a" * 5000, "b"]))
    assert scores == [0.1, 0.9]
    assert sent[0]["query"] == "q" and sent[0]["truncate"] is True and len(sent[0]["texts"][0]) == 2000


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (httpx.Response(200, json=[{"index": 0, "score": 0.5}]), ErrorCode.internal),  # a passage left unscored
        (httpx.Response(200, json=[{"index": 7, "score": 0.5}, {"index": 1, "score": 0.1}]), ErrorCode.internal),
        (httpx.Response(200, text="not json"), ErrorCode.internal),
        (httpx.Response(503), ErrorCode.unavailable),
        (httpx.Response(429), ErrorCode.rate_limited),
        (httpx.Response(424, text="model is not a re-ranker"), ErrorCode.invalid_input),
        (httpx.Response(302, headers={"Location": "http://elsewhere/"}), ErrorCode.invalid_input),
    ],
)
def test_tei_client_refuses_a_bad_reply(reply: httpx.Response, code: ErrorCode):
    with pytest.raises(RuntimeFailure) as exc:
        asyncio.run(_tei(lambda request: reply).rerank("q", ["a", "b"]))
    assert exc.value.code == code


def test_the_reranker_endpoint_passes_the_ssrf_guard():
    with pytest.raises(RuntimeFailure):
        reranker_for({"baseUrl": "http://169.254.169.254"}, {}, lambda ref: "", allow_private_endpoints=False)
    made = reranker_for(
        {"baseUrl": "http://127.0.0.1:8093", "timeoutMs": 800},
        {},
        lambda ref: "",
        allow_private_endpoints=True,
        allowed_ports=frozenset({8093}),
    )
    assert made.timeout_s == 0.8 and "token redacted" in repr(made)


def test_tei_info_for_the_deploy_probe():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/info" and not request.content
        return httpx.Response(200, json={"model_id": "BAAI/bge-reranker-base", "model_type": {"reranker": {"id2label": {}}}})

    assert asyncio.run(_tei(handler).info()) == {"modelId": "BAAI/bge-reranker-base", "reranker": True}
    embedder = _tei(lambda request: httpx.Response(200, json={"model_id": "x", "model_type": {"embedding": {"pooling": "cls"}}}))
    assert asyncio.run(embedder.info())["reranker"] is False


def test_the_deploy_plan_lists_the_reranker_and_its_egress(registry):
    from iakare_api.runtime.deploy import dependencies
    from iakare_core import deploy

    plan = compile_serving(hybrid_stack(reranker=True), registry)
    deps = {d.node: d for d in dependencies(plan)}
    assert deps["rerank"].kind == "reranker" and deps["rerank"].detail == {"baseUrl": "http://127.0.0.1:8093", "modelId": "test-reranker"}
    assert deploy._probes(deps["rerank"])[1] == "it serves test-reranker as a re-ranker"
