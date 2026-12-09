from __future__ import annotations

import asyncio
import dataclasses
import uuid
from typing import Any

import pytest
from qdrant_client import AsyncQdrantClient

from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import REGISTERED_ADAPTERS
from iakare_runtime import rag
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import (
    EXECUTABLE_COMPONENTS,
    ActiveIndex,
    ChunkRecord,
    NotRunnable,
    compile_ingestion,
    compile_serving,
    invoke,
)
from iakare_runtime.factory import MODEL_KINDS, embedding_fingerprint
from iakare_runtime.providers.base import ChatRequest, Completion
from iakare_runtime.vector import EVERYONE, QdrantIndex
from tests.runtime.fakes import FakeProvider, embed_text, runnable_stack


def test_registry_and_runtime_agree_on_executable_components():
    assert {r.split("@")[0] for r in REGISTERED_ADAPTERS} == set(EXECUTABLE_COMPONENTS)
    assert set(MODEL_KINDS) <= EXECUTABLE_COMPONENTS


def test_compile_docs_qa_lean(registry):
    plan = compile_serving(runnable_stack(), registry)
    assert (plan.entry.qid, plan.agent.qid, plan.response.qid, plan.model.qid) == ("entry", "agent", "response", "model")
    assert plan.retrieval and plan.vector and plan.embedder
    skipped = {n["node"]: n["reason"] for n in plan.not_executed}
    assert set(skipped) == {"upload", "parser", "chunk", "ingest"}
    assert all("ingestion pipeline" in r for r in skipped.values())
    ing = compile_ingestion(runnable_stack(), registry)
    assert (ing.upload.qid, ing.parser.qid, ing.chunker.qid, ing.vector.qid) == ("upload", "parser", "chunk", "index")


def _reasons(fn: Any) -> str:
    with pytest.raises(NotRunnable) as exc:
        fn()
    return " | ".join(r["reason"] for r in exc.value.reasons)


def test_compile_blocks_honestly(registry):
    support = runnable_stack("support_agent")
    why = _reasons(lambda: compile_serving(support, registry))
    assert "'tools': 'baseUrl' is not set" in why and "allow at least one tool" in why

    # No documented fallback (OpenAI-compatible endpoint): an empty modelId still blocks.
    missing = runnable_stack()
    node = next(n for n in missing.nodes if n.id == "model")
    node.componentRef, node.config = "model.openai-compatible@0.1.0", {"baseUrl": "http://127.0.0.1:1/v1"}
    assert "'modelId' is not set" in _reasons(lambda: compile_serving(missing, registry))

    disabled = runnable_stack()
    next(n for n in disabled.nodes if n.id == "model").enabled = False
    assert "disabled" in _reasons(lambda: compile_serving(disabled, registry))

    no_entry = runnable_stack()
    no_entry.entrypoints = []
    assert "no entrypoint" in _reasons(lambda: compile_serving(no_entry, registry))

    chat = runnable_stack("chat")
    assert "no ingestion pipeline" in _reasons(lambda: compile_ingestion(chat, registry))


# ---------------------------------------------------------------- invocation


class MemKnowledge:
    """In-memory stand-in for the database side (the API uses DbKnowledge)."""

    def __init__(self, alias: str | None, fingerprint: str, chunks: dict[str, tuple[ChunkRecord, list[str]]]) -> None:
        self.alias, self.fingerprint, self.data = alias, fingerprint, chunks

    def active_index(self, vector_qid: str) -> ActiveIndex | None:
        return ActiveIndex(self.alias, self.fingerprint, len(embed_text("x"))) if self.alias else None

    def chunks(self, vector_qid: str, ids: list[str], principal: str) -> dict[str, ChunkRecord]:
        return {i: rec for i, (rec, acl) in self.data.items() if i in ids and (EVERYONE in acl or principal in acl)}


DOCS = {
    "refunds": ("Refunds are processed within 5 business days.", [EVERYONE]),
    "salaries": ("Salary bands for engineers are confidential.", ["bob"]),
}


async def _indexed() -> tuple[QdrantIndex, dict[str, tuple[ChunkRecord, list[str]]]]:
    index = QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    await index.ensure_collection("c_v1", len(embed_text("x")))
    data, points = {}, []
    for doc, (text, acl) in DOCS.items():
        cid = str(uuid.uuid4())
        data[cid] = (ChunkRecord(doc, f"{doc}.pdf", 1, text), acl)
        points.append((cid, embed_text(text), {"acl": acl, "document_id": doc}))
    await index.upsert("c_v1", points)
    await index.publish("alias", "c_v1")
    return index, data


def _go(plan: Any, question: str, principal: str, provider: FakeProvider, knowledge: Any, index: Any) -> Any:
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
    )


def test_rag_answer_with_citations_and_acl(registry):
    plan = compile_serving(runnable_stack(), registry)
    fp = embedding_fingerprint(plan.embedder.config)

    async def scenario() -> None:
        index, data = await _indexed()
        knowledge = MemKnowledge("alias", fp, data)
        provider = FakeProvider()
        res = await _go(plan, "How long do refunds take?", "alice", provider, knowledge, index)
        assert not res.no_evidence and res.citations[0]["documentId"] == "refunds"
        assert res.citations[0]["filename"] == "refunds.pdf" and res.citations[0]["page"] == 1
        sent = provider.requests[-1]
        assert sent.system.startswith(rag.SYSTEM_PROMPT) and "Salary" not in sent.messages[-1].content  # ACL: alice never sees it
        assert [s.name for s in res.spans] == ["embed.query", "retrieve", "model.generate"]
        # The ranked documents, in memory for label-based metrics (ADR-0029); alice's ACL applies to them too.
        assert res.retrieved and res.retrieved[0] == {"documentId": "refunds", "filename": "refunds.pdf"}
        assert all(r["documentId"] != "salaries" for r in res.retrieved)

        bob = FakeProvider()
        res_bob = await _go(plan, "salary bands engineers", "bob", bob, knowledge, index)
        assert "Salary bands" in bob.requests[-1].messages[-1].content and res_bob.citations
        await index.close()

    asyncio.run(scenario())


def test_rag_without_index_or_evidence_does_not_call_the_model(registry):
    plan = compile_serving(runnable_stack(), registry)
    fp = embedding_fingerprint(plan.embedder.config)

    async def scenario() -> None:
        index, data = await _indexed()
        provider = FakeProvider()
        res = await _go(plan, "anything", "alice", provider, MemKnowledge(None, fp, {}), index)
        assert res.no_evidence and res.answer == rag.NO_EVIDENCE and not provider.requests
        only_private = {k: v for k, v in data.items() if v[1] == ["bob"]}
        res2 = await _go(plan, "salary bands", "alice", provider, MemKnowledge("alias", fp, only_private), index)
        assert res2.no_evidence and not provider.requests
        await index.close()

    asyncio.run(scenario())


def test_rag_refuses_when_embedding_model_changed(registry):
    plan = compile_serving(runnable_stack(), registry)

    async def scenario() -> None:
        index, data = await _indexed()
        with pytest.raises(RuntimeFailure, match="reindex") as exc:
            await _go(plan, "refunds", "alice", FakeProvider(), MemKnowledge("alias", "other:model:native", data), index)
        assert exc.value.code == ErrorCode.invalid_input
        await index.close()

    asyncio.run(scenario())


def test_invalid_citation_numbers_are_reported(registry):
    plan = compile_serving(runnable_stack(), registry)
    fp = embedding_fingerprint(plan.embedder.config)

    async def scenario() -> None:
        index, data = await _indexed()
        res = await _go(plan, "refunds", "alice", FakeProvider("See [1] and [9]."), MemKnowledge("alias", fp, data), index)
        assert res.invalid_citations == [9] and len(res.citations) == 1
        await index.close()

    asyncio.run(scenario())


class SlowProvider(FakeProvider):
    async def generate(self, request: ChatRequest) -> Completion:
        await asyncio.sleep(2)
        return await super().generate(request)


def test_chat_path_and_deadline(registry):
    plan = compile_serving(runnable_stack("chat"), registry)
    provider = FakeProvider()
    res = asyncio.run(_go(plan, "hello", "alice", provider, None, None))
    assert res.answer == "fake reply" and provider.requests[-1].system.startswith(rag.CHAT_SYSTEM_PROMPT) and not res.citations

    fast = dataclasses.replace(plan, agent=dataclasses.replace(plan.agent, config={**plan.agent.config, "deadlineMs": 100}))
    with pytest.raises(RuntimeFailure) as exc:
        asyncio.run(_go(fast, "hello", "alice", SlowProvider(), None, None))
    assert exc.value.code == ErrorCode.timeout
    assert exc.value.agent_deadline and exc.value.diagnostics()["agentDeadline"]  # the design's deadline (M4-11)


def test_a_provider_timeout_before_the_deadline_is_not_the_agent_deadline(registry):
    plan = compile_serving(runnable_stack("chat"), registry)

    class TimesOut(FakeProvider):
        async def generate(self, request):  # type: ignore[no-untyped-def]
            raise RuntimeFailure(ErrorCode.timeout, "fake: request timed out")

    with pytest.raises(RuntimeFailure) as exc:
        asyncio.run(_go(plan, "hello", "alice", TimesOut(), None, None))
    assert exc.value.code == ErrorCode.timeout and not exc.value.agent_deadline
    assert "agentDeadline" not in exc.value.diagnostics()


def test_citation_parsing_and_budget():
    sources = [rag.Source(0, f"c{i}", "d", "f", 1, 1.0, "x" * 400) for i in range(5)] + [rag.Source(0, "c0", "d", "f", 1, 1.0, "dup")]
    kept = rag.assemble(sources, token_budget=250)  # 1000 chars -> two 400-char chunks fit
    assert [s.n for s in kept] == [1, 2] and len({s.chunk_id for s in kept}) == 2
    used, invalid = rag.cited("A [2] B [1][2] C [7]", kept)
    assert [s.n for s in used] == [2, 1] and invalid == [7]


def test_empty_model_ids_run_with_documented_defaults(registry):
    stack = runnable_stack()
    for n in stack.nodes:
        if n.id in ("model", "embed"):
            n.config["modelId"] = None
    plan = compile_serving(stack, registry)
    gemini = registry.get("model.gemini@0.1.0").constraints.fallbacks[0].value
    embed = registry.get("embedding.provider@0.1.0").constraints.fallbacks[0].value
    assert plan.model.config["modelId"] == gemini
    assert plan.embedder is not None and plan.embedder.config["modelId"] == embed
    assert {(d["node"], d["value"]) for d in plan.defaults} == {("model", gemini), ("embed", embed)}
    assert all(d["source"].startswith("https://") for d in plan.defaults)
    # The revision itself is never rewritten.
    assert next(n for n in stack.nodes if n.id == "model").config["modelId"] is None
    ing = compile_ingestion(stack, registry)
    assert ing.embedder.config["modelId"] == embed and len(ing.defaults) == 1


def test_embedding_default_only_for_its_provider(registry):
    stack = runnable_stack()
    embed = next(n for n in stack.nodes if n.id == "embed")
    embed.config.update(provider="openai", modelId=None)
    assert "'embed': 'modelId' is not set" in _reasons(lambda: compile_ingestion(stack, registry))
