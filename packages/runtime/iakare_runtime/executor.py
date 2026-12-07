"""Compile an immutable revision into an execution plan and run it (spec 14, ADR-0009).

M2 serving shape: runtime.http → agent.bounded → runtime.response; the agent depends on one model and optionally on
retrieval.dense (→ vector.qdrant + embedding.provider) and memory.session. Anything else on the serving path blocks
the invocation with a reason; nodes off the path are reported, never silently claimed as executed.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from iakare_core.composition.flatten import FlatGraph, FlatNode, flatten
from iakare_core.ir.models import EdgeKind, StackSpec
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime import rag
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.factory import component_id, embedding_fingerprint
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Completion, Provider, StreamingProvider

T = TypeVar("T")


class NotRunnable(Exception):
    def __init__(self, reasons: list[dict[str, str]]) -> None:
        super().__init__("; ".join(r["reason"] for r in reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class PlanNode:
    qid: str
    component: str
    config: dict[str, Any]
    credential_refs: dict[str, str]

    @classmethod
    def of(cls, fn: FlatNode) -> PlanNode:
        return cls(fn.qid, component_id(fn.node.componentRef), dict(fn.node.config), dict(fn.node.credentialRefs))


@dataclass(frozen=True)
class ServingPlan:
    entry: PlanNode
    agent: PlanNode
    response: PlanNode
    model: PlanNode
    retrieval: PlanNode | None = None
    vector: PlanNode | None = None
    embedder: PlanNode | None = None
    memory: PlanNode | None = None
    not_executed: list[dict[str, str]] = field(default_factory=list)
    defaults: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class IngestionPlan:
    upload: PlanNode
    parser: PlanNode
    chunker: PlanNode
    indexer: PlanNode
    embedder: PlanNode
    vector: PlanNode
    defaults: list[dict[str, Any]] = field(default_factory=list)


class _Graph:
    def __init__(self, stack: StackSpec, registry: Registry) -> None:
        self.flat: FlatGraph = flatten(stack)
        self.registry = registry
        self.reasons: list[dict[str, str]] = []
        self.defaults: list[dict[str, Any]] = []

    def node(self, qid: str) -> FlatNode:
        return self.flat.nodes[qid]

    def data_targets(self, qid: str) -> list[str]:
        return [e.target.node for e in self.flat.edges if e.kind == EdgeKind.data and e.source.node == qid]

    def data_sources(self, qid: str, port: str) -> list[str]:
        return [e.source.node for e in self.flat.edges if e.kind == EdgeKind.data and e.target.node == qid and e.target.port == port]

    def dependency(self, qid: str, port: str) -> str | None:
        found = [e.source.node for e in self.flat.edges if e.kind == EdgeKind.dependency and e.target.node == qid and e.target.port == port]
        return found[0] if found else None

    def require(self, qid: str | None, expected: tuple[str, ...], role: str) -> PlanNode | None:
        if qid is None:
            self.reasons.append({"node": "", "reason": f"missing {role}"})
            return None
        fn = self.node(qid)
        comp = component_id(fn.node.componentRef)
        manifest = self.registry.get(fn.node.componentRef)
        if not fn.node.enabled:
            self.reasons.append({"node": qid, "reason": f"'{qid}' is disabled"})
        elif comp not in expected:
            self.reasons.append({"node": qid, "reason": f"'{qid}' ({comp}) cannot be the {role} in this version"})
        elif manifest is None or not manifest.executable:
            milestone = manifest.targetMilestone if manifest else "?"
            self.reasons.append({"node": qid, "reason": f"'{qid}' ({comp}) has no runtime adapter yet (planned for {milestone})"})
        else:
            return PlanNode.of(fn)
        return None


MODEL_COMPONENTS = ("model.gemini", "model.openai", "model.anthropic", "model.openai-compatible")
INGESTION_COMPONENTS = ("source.upload", "parser.pdf-text", "chunker.recursive", "ingestion.indexer")
SERVING_COMPONENTS = (
    "runtime.http",
    "agent.bounded",
    "runtime.response",
    "memory.session",
    "retrieval.dense",
    "vector.qdrant",
    "embedding.provider",
    *MODEL_COMPONENTS,
)
# Every component the executor can run; tests keep this equal to the registry's REGISTERED_ADAPTERS.
EXECUTABLE_COMPONENTS = frozenset(SERVING_COMPONENTS + INGESTION_COMPONENTS)


def _check_config(g: _Graph, plan_node: PlanNode | None, keys: tuple[str, ...]) -> None:
    """Empty keys take the manifest's documented fallback (recorded in plan.defaults); otherwise they block."""
    if plan_node is None:
        return
    manifest = g.registry.get(g.node(plan_node.qid).node.componentRef)
    for key in keys:
        if plan_node.config.get(key) not in (None, ""):
            continue
        fb = manifest.constraints.fallback_for(key, plan_node.config) if manifest else None
        if fb is not None:
            plan_node.config[key] = fb.value
            g.defaults.append({"node": plan_node.qid, "key": key, "value": fb.value, "source": fb.source})
        else:
            g.reasons.append({"node": plan_node.qid, "reason": f"'{plan_node.qid}': '{key}' is not set"})


def _embedder_keys(embedder: PlanNode | None) -> tuple[str, ...]:
    if embedder is not None and embedder.config.get("provider") == "openai-compatible":
        return ("provider", "modelId", "baseUrl")
    return ("provider", "modelId")


def compile_serving(stack: StackSpec, registry: Registry) -> ServingPlan:
    g = _Graph(stack, registry)
    if not stack.entrypoints:
        raise NotRunnable([{"node": "", "reason": "the architecture has no entrypoint"}])
    entry_qid = stack.entrypoints[0].node
    if entry_qid not in g.flat.nodes:
        raise NotRunnable([{"node": entry_qid, "reason": "entrypoint must be a top-level component"}])

    # Walk the data path entry → … → response; M2 accepts exactly entry → agent → response.
    path = [entry_qid]
    while len(path) < 10:
        nxt = g.data_targets(path[-1])
        if len(nxt) != 1:
            break
        path.append(nxt[0])
    entry = g.require(entry_qid, ("runtime.http",), "entrypoint")
    for qid in path[1:-1]:
        comp = component_id(g.node(qid).node.componentRef)
        if comp != "agent.bounded":
            manifest = registry.get(g.node(qid).node.componentRef)
            milestone = manifest.targetMilestone if manifest else "?"
            g.reasons.append(
                {"node": qid, "reason": f"'{qid}' ({comp}) on the request path is not executable yet (planned for {milestone})"}
            )
    agents = [q for q in path if component_id(g.node(q).node.componentRef) == "agent.bounded"]
    agent = g.require(agents[0] if agents else None, ("agent.bounded",), "agent")
    response = g.require(path[-1] if len(path) > 1 else None, ("runtime.response",), "response")
    model = retrieval = vector = embedder = memory = None
    if agents:
        a = agents[0]
        model = g.require(g.dependency(a, "model"), MODEL_COMPONENTS, "model")
        if g.dependency(a, "toolkit"):
            g.reasons.append({"node": a, "reason": "tool calling (MCP toolkit) is not supported yet (planned for M3)"})
        if (r := g.dependency(a, "retrieval")) is not None:
            retrieval = g.require(r, ("retrieval.dense",), "retriever")
            vector = g.require(g.dependency(r, "index"), ("vector.qdrant",), "vector index")
            embedder = g.require(g.dependency(r, "embedder"), ("embedding.provider",), "embedder")
        if (m := g.dependency(a, "memory")) is not None:
            memory = g.require(m, ("memory.session",), "memory")
    _check_config(g, model, ("modelId", "baseUrl") if model and model.component == "model.openai-compatible" else ("modelId",))
    _check_config(g, embedder, _embedder_keys(embedder))
    _check_config(g, vector, ("collection",))
    if g.reasons or not (entry and agent and response and model):
        raise NotRunnable(g.reasons or [{"node": "", "reason": "incomplete serving path"}])

    used = {p.qid for p in (entry, agent, response, model, retrieval, vector, embedder, memory) if p}
    not_executed = []
    for qid, fn in sorted(g.flat.nodes.items()):
        if qid in used:
            continue
        comp = component_id(fn.node.componentRef)
        why = (
            "runs in the ingestion pipeline (Knowledge panel)" if comp in INGESTION_COMPONENTS else "not on the request path; not executed"
        )
        not_executed.append({"node": qid, "component": comp, "reason": why})
    return ServingPlan(entry, agent, response, model, retrieval, vector, embedder, memory, not_executed, g.defaults)


def compile_ingestion(stack: StackSpec, registry: Registry) -> IngestionPlan:
    g = _Graph(stack, registry)
    indexers = [q for q, fn in g.flat.nodes.items() if component_id(fn.node.componentRef) == "ingestion.indexer"]
    if not indexers:
        raise NotRunnable([{"node": "", "reason": "the architecture has no ingestion pipeline (ingestion.indexer)"}])
    ix = indexers[0]
    indexer = g.require(ix, ("ingestion.indexer",), "indexer")
    chunk_src = g.data_sources(ix, "chunks")
    chunker = g.require(chunk_src[0] if chunk_src else None, ("chunker.recursive",), "chunker")
    parser_src = g.data_sources(chunk_src[0], "parsed") if chunk_src else []
    parser = g.require(parser_src[0] if parser_src else None, ("parser.pdf-text",), "parser")
    upload_src = g.data_sources(parser_src[0], "documents") if parser_src else []
    upload = g.require(upload_src[0] if upload_src else None, ("source.upload",), "upload source")
    embedder = g.require(g.dependency(ix, "embedder"), ("embedding.provider",), "embedder")
    vector = g.require(g.dependency(ix, "index"), ("vector.qdrant",), "vector index")
    _check_config(g, embedder, _embedder_keys(embedder))
    _check_config(g, vector, ("collection",))
    if g.reasons or not (indexer and chunker and parser and upload and embedder and vector):
        raise NotRunnable(g.reasons or [{"node": "", "reason": "incomplete ingestion pipeline"}])
    return IngestionPlan(upload, parser, chunker, indexer, embedder, vector, g.defaults)


# ---------------------------------------------------------------- execution


@dataclass(frozen=True)
class ActiveIndex:
    alias: str
    fingerprint: str
    dimensions: int


@dataclass(frozen=True)
class ChunkRecord:
    document_id: str
    filename: str
    page: int
    text: str


class Knowledge(Protocol):
    def active_index(self, vector_qid: str) -> ActiveIndex | None: ...

    def chunks(self, vector_qid: str, ids: list[str], principal: str) -> dict[str, ChunkRecord]: ...


class Memory(Protocol):
    def load(self, session_id: str, *, max_messages: int, ttl_seconds: int) -> list[ChatMessage]: ...

    def append(self, session_id: str, messages: list[ChatMessage]) -> None: ...


class Retriever(Protocol):
    async def query(self, alias: str, vector: list[float], *, top_k: int, principal: str) -> list[Any]: ...


@dataclass
class Span:
    name: str
    node: str | None
    start_ms: float
    duration_ms: float = 0.0
    status: str = "ok"
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class InvokeResult:
    answer: str
    citations: list[dict[str, Any]]
    invalid_citations: list[int]
    no_evidence: bool
    model: str
    input_tokens: int | None
    output_tokens: int | None
    spans: list[Span]


class Tracer:
    def __init__(self) -> None:
        self.t0 = time.perf_counter()
        self.spans: list[Span] = []

    async def span(self, name: str, node: str | None, fn: Callable[[], Awaitable[T]], **attrs: Any) -> T:
        span = Span(name, node, round((time.perf_counter() - self.t0) * 1000, 1), attributes=dict(attrs))
        self.spans.append(span)
        try:
            return await fn()
        except RuntimeFailure as exc:
            span.status = exc.code.value
            raise
        finally:
            span.duration_ms = round((time.perf_counter() - self.t0) * 1000 - span.start_ms, 1)


def _timeout_s(node: PlanNode, deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeFailure(ErrorCode.timeout, "deadline exceeded")
    return min(remaining, int(node.config.get("timeoutMs") or 30000) / 1000)


OnDelta = Callable[[str], Awaitable[None]]


async def _generate(provider: Provider, request: ChatRequest, on_delta: OnDelta | None) -> Completion:
    if on_delta is None or not isinstance(provider, StreamingProvider):
        completion = await provider.generate(request)
        if on_delta:
            await on_delta(completion.text)  # no streaming capability: one chunk with the whole answer
        return completion
    final: Completion | None = None
    async for item in provider.generate_stream(request):
        if isinstance(item, Completion):
            final = item
        else:
            await on_delta(item)
    if final is None:
        raise RuntimeFailure(ErrorCode.internal, f"{provider.name}: stream ended without a final message")
    return final


async def invoke(
    plan: ServingPlan,
    question: str,
    *,
    principal: str,
    session_id: str | None,
    model_provider: Provider,
    embed_provider: Provider | None,
    retriever: Retriever | None,
    knowledge: Knowledge | None,
    memory: Memory | None,
    tracer: Tracer | None = None,
    on_delta: OnDelta | None = None,
) -> InvokeResult:
    """Run one request. With on_delta, answer text is pushed as it is generated (streaming providers) or once."""
    tracer = tracer or Tracer()
    deadline_ms = int(plan.agent.config.get("deadlineMs") or 30000)
    deadline = time.monotonic() + deadline_ms / 1000
    try:
        async with asyncio.timeout(deadline_ms / 1000):
            return await _run(
                plan,
                question,
                principal,
                session_id,
                model_provider,
                embed_provider,
                retriever,
                knowledge,
                memory,
                tracer,
                deadline,
                on_delta,
            )
    except TimeoutError:
        raise RuntimeFailure(ErrorCode.timeout, f"deadline of {deadline_ms} ms exceeded") from None


async def _run(
    plan: ServingPlan,
    question: str,
    principal: str,
    session_id: str | None,
    model_provider: Provider,
    embed_provider: Provider | None,
    retriever: Retriever | None,
    knowledge: Knowledge | None,
    memory: Memory | None,
    tracer: Tracer,
    deadline: float,
    on_delta: OnDelta | None = None,
) -> InvokeResult:
    history: list[ChatMessage] = []
    if plan.memory and memory and session_id:
        cfg = plan.memory.config
        history = memory.load(session_id, max_messages=int(cfg.get("maxMessages") or 20), ttl_seconds=int(cfg.get("ttlSeconds") or 3600))

    sources: list[rag.Source] = []
    if plan.retrieval and plan.vector and plan.embedder:
        if not (knowledge and retriever and embed_provider):
            raise RuntimeFailure(ErrorCode.unavailable, "retrieval dependencies are not available")
        active = knowledge.active_index(plan.vector.qid)
        if active is not None:
            if active.fingerprint != embedding_fingerprint(plan.embedder.config):
                raise RuntimeFailure(
                    ErrorCode.invalid_input, "the embedding model changed since the documents were indexed: reindex the knowledge base"
                )
            emb = plan.embedder
            ep = embed_provider
            qvec = (
                await tracer.span(
                    "embed.query",
                    emb.qid,
                    lambda: ep.embed(
                        str(emb.config["modelId"]), [question], dimensions=emb.config.get("dimensions"), timeout_s=_timeout_s(emb, deadline)
                    ),
                )
            )[0]
            if len(qvec) != active.dimensions:
                raise RuntimeFailure(ErrorCode.invalid_input, "query and index dimensions differ: reindex the knowledge base")
            top_k = int(plan.retrieval.config.get("topK") or 5)
            hits = await tracer.span(
                "retrieve", plan.retrieval.qid, lambda: retriever.query(active.alias, qvec, top_k=top_k, principal=principal), topK=top_k
            )
            # Verify against the database: only chunks of active documents this principal may read (defence in depth).
            records = knowledge.chunks(plan.vector.qid, [h.id for h in hits], principal)
            candidates = [
                rag.Source(0, h.id, records[h.id].document_id, records[h.id].filename, records[h.id].page, h.score, records[h.id].text)
                for h in hits
                if h.id in records
            ]
            sources = rag.assemble(candidates, plan.retrieval.config.get("tokenBudget"))
            tracer.spans[-1].attributes.update(hits=len(hits), verified=len(candidates), used=len(sources))
        if not sources:
            # No evidence: answer honestly without calling the model.
            answer = rag.NO_EVIDENCE
            if on_delta:
                await on_delta(answer)
            if plan.memory and memory and session_id:
                memory.append(session_id, [ChatMessage("user", question), ChatMessage("assistant", answer)])
            return InvokeResult(answer, [], [], True, str(plan.model.config.get("modelId")), None, None, tracer.spans)

    system = rag.SYSTEM_PROMPT if plan.retrieval else rag.CHAT_SYSTEM_PROMPT
    content = rag.user_message(question, sources) if plan.retrieval else question
    max_out = plan.model.config.get("maxOutputTokens") or plan.agent.config.get("maxTokens") or 1024
    request = ChatRequest(
        model=str(plan.model.config["modelId"]),
        system=system,
        messages=[*history, ChatMessage("user", content)],
        max_output_tokens=int(max_out),
        temperature=plan.model.config.get("temperature"),
        timeout_s=_timeout_s(plan.model, deadline),
        reasoning_effort=plan.model.config.get("reasoningEffort"),
    )
    completion = await tracer.span(
        "model.generate", plan.model.qid, lambda: _generate(model_provider, request, on_delta), model=request.model
    )
    tracer.spans[-1].attributes["streamed"] = bool(on_delta and isinstance(model_provider, StreamingProvider))
    tracer.spans[-1].attributes.update(inputTokens=completion.input_tokens, outputTokens=completion.output_tokens)
    used, invalid = rag.cited(completion.text, sources)
    if plan.memory and memory and session_id:
        memory.append(session_id, [ChatMessage("user", question), ChatMessage("assistant", completion.text)])
    citations = [
        {
            "n": s.n,
            "chunkId": s.chunk_id,
            "documentId": s.document_id,
            "filename": s.filename,
            "page": s.page,
            "score": round(s.score, 4),
            "text": s.text,
        }
        for s in used
    ]
    no_evidence = bool(plan.retrieval) and completion.text.strip().startswith(rag.NO_EVIDENCE)
    return InvokeResult(
        completion.text, citations, invalid, no_evidence, request.model, completion.input_tokens, completion.output_tokens, tracer.spans
    )
