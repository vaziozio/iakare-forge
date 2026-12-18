"""Compile an immutable revision into an execution plan and run it (spec 14, ADR-0009).

Serving shape: runtime.http → [security.input] → agent.bounded → [security.output] → runtime.response; the agent
depends on one model and optionally on retrieval.dense (→ vector.qdrant + embedding.provider), memory.session and MCP
toolkits (M3: bounded tool loop, spec 12; deterministic guardrails, ADR-0013).
Anything else on the serving path blocks the invocation with a reason; nodes off the path are reported, never
silently claimed as executed.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from iakare_core import pricing
from iakare_core.composition.flatten import FlatGraph, FlatNode, flatten
from iakare_core.evaluation import judge as judging
from iakare_core.ir.models import EdgeKind, StackSpec, parse_component_ref
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime import guardrails, longterm, rag
from iakare_runtime import messages as replies
from iakare_runtime.actions import (
    DEFAULT_TTL_SECONDS,
    ActionStore,
    Decision,
    PendingAction,
    arguments_hash,
    new_action_id,
    reply_decision,
)
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.factory import MODEL_KINDS, component_id, embedding_fingerprint
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Completion, Provider, StreamingProvider, ToolCall, ToolDef

if TYPE_CHECKING:
    from iakare_runtime.tools.mcp_toolkit import ToolOutcome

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
    version: str = ""  # the component's version, for adapters whose behaviour depends on it (chunker.recursive)

    @classmethod
    def of(cls, fn: FlatNode) -> PlanNode:
        name, version = parse_component_ref(fn.node.componentRef)
        return cls(fn.qid, name, dict(fn.node.config), dict(fn.node.credentialRefs), version)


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
    toolkits: tuple[PlanNode, ...] = ()
    input_guard: PlanNode | None = None
    output_guard: PlanNode | None = None
    evaluation: EvaluationPlan | None = None
    # runtime.maxDailyEvaluationCostUsd of the design (ADR-0026): None means no money budget for evaluations.
    eval_budget_usd: float | None = None
    reranker: PlanNode | None = None  # on a hybrid retriever's reranker port (ADR-0038)
    fallbacks: tuple[PlanNode, ...] = ()  # the agent's fallback models, in the order they are tried (ADR-0039)
    longterm: PlanNode | None = None  # long-term memory per customer (ADR-0041)


@dataclass(frozen=True)
class EvaluationPlan:
    """The design's evaluator node (ADR-0021): off the request path, it never blocks or changes a run."""

    evaluator: PlanNode
    judge: PlanNode | None
    online: bool  # sampleRate > 0 and its online input connected
    sample_rate: float
    judged: tuple[str, ...]  # judged metrics it asks for (faithfulness, answer_relevance)
    every_run: tuple[str, ...]  # measured on every run (latency, error_rate, token_usage)
    not_measured: dict[str, str]  # metric -> why it is not measured
    off_reason: str | None  # why online scoring is off, when it is
    # ADR-0023: no judge on the port, so the answering model judges its own answers (a known bias, labelled).
    self_judged: bool = False
    judge_problem: str | None = None  # why the connected judge cannot be used (online off, offline refused)
    daily_budget_usd: float | None = None  # runtime.maxDailyEvaluationCostUsd (ADR-0026)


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

    def dependencies(self, qid: str, port: str) -> list[str]:
        return [e.source.node for e in self.flat.edges if e.kind == EdgeKind.dependency and e.target.node == qid and e.target.port == port]

    def dependency(self, qid: str, port: str) -> str | None:
        found = self.dependencies(qid, port)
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
PARSER_COMPONENTS = ("parser.pdf-text", "parser.http")
# Every chunker the registry lists; only chunker.recursive has an adapter, the others report "planned" (ADR-0033).
CHUNKER_CHOICES = ("chunker.recursive", "chunker.fixed-size", "chunker.semantic", "chunker.llm", "chunker.structure")
INGESTION_COMPONENTS = ("source.upload", *PARSER_COMPONENTS, "chunker.recursive", "ingestion.indexer")
SERVING_COMPONENTS = (
    "runtime.http",
    "agent.bounded",
    "runtime.response",
    "memory.session",
    "memory.longterm",
    "retrieval.dense",
    "retrieval.hybrid",
    "reranker.tei",
    "vector.qdrant",
    "embedding.provider",
    "toolkit.mcp-http",
    "security.input",
    "security.output",
    *MODEL_COMPONENTS,
)
# Every component the executor can run; tests keep this equal to the registry's REGISTERED_ADAPTERS.
# Off the request path: scores runs in the background (ADR-0021).
EVALUATION_COMPONENTS = ("evaluator.bundle",)
EXECUTABLE_COMPONENTS = frozenset(SERVING_COMPONENTS + INGESTION_COMPONENTS + EVALUATION_COMPONENTS)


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


def agent_zone(config: dict[str, Any]) -> ZoneInfo:
    """The agent's IANA time zone; raises ValueError when it is unknown."""
    name = str(config.get("timezone") or "UTC")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"unknown time zone '{name}'") from None


def _check_agent(g: _Graph, agent: PlanNode) -> None:
    if agent.config.get("systemPromptRef"):
        g.reasons.append(
            {
                "node": agent.qid,
                "reason": f"'{agent.qid}': systemPromptRef (a prompt store) is not supported yet; write the text in 'instructions'",
            }
        )
    try:
        agent_zone(agent.config)
    except ValueError as exc:
        g.reasons.append({"node": agent.qid, "reason": f"'{agent.qid}': {exc} (use an IANA name such as America/Sao_Paulo)"})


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

    # Walk the data path entry → [input check] → agent → [output check] → response.
    path = [entry_qid]
    while len(path) < 10:
        nxt = g.data_targets(path[-1])
        if len(nxt) != 1:
            break
        path.append(nxt[0])
    entry = g.require(entry_qid, ("runtime.http",), "entrypoint")
    middle = [(q, component_id(g.node(q).node.componentRef)) for q in path[1:-1]]
    agents = [q for q, comp in middle if comp == "agent.bounded"]
    agent_at = path.index(agents[0]) if agents else len(path)
    input_guard = output_guard = None
    for qid, comp in middle:
        at = path.index(qid)
        if comp == "agent.bounded":
            continue
        if comp == "security.input" and at < agent_at and input_guard is None:
            input_guard = g.require(qid, ("security.input",), "input check")
        elif comp == "security.output" and at > agent_at and output_guard is None:
            output_guard = g.require(qid, ("security.output",), "output check")
        elif comp in ("security.input", "security.output"):
            where = "before" if comp == "security.input" else "after"
            g.reasons.append({"node": qid, "reason": f"'{qid}' ({comp}) must appear once, {where} the agent on the request path"})
        else:
            manifest = registry.get(g.node(qid).node.componentRef)
            milestone = manifest.targetMilestone if manifest else "?"
            g.reasons.append(
                {"node": qid, "reason": f"'{qid}' ({comp}) on the request path is not executable yet (planned for {milestone})"}
            )
    agent = g.require(agents[0] if agents else None, ("agent.bounded",), "agent")
    response = g.require(path[-1] if len(path) > 1 else None, ("runtime.response",), "response")
    model = retrieval = vector = embedder = memory = reranker = longterm = None
    toolkits: list[PlanNode] = []
    fallbacks: list[PlanNode] = []
    if agents:
        a = agents[0]
        model = g.require(g.dependency(a, "model"), MODEL_COMPONENTS, "model")
        fallbacks = _fallbacks(g, a, model)
        for t in g.dependencies(a, "toolkit"):
            if (tk := g.require(t, ("toolkit.mcp-http",), "toolkit")) is not None:
                toolkits.append(tk)
        if (r := g.dependency(a, "retrieval")) is not None:
            retrieval = g.require(r, ("retrieval.dense", "retrieval.hybrid"), "retriever")
            vector = g.require(g.dependency(r, "index"), ("vector.qdrant",), "vector index")
            embedder = g.require(g.dependency(r, "embedder"), ("embedding.provider",), "embedder")
            if (rr := g.dependency(r, "reranker")) is not None:
                reranker = g.require(rr, ("reranker.tei",), "reranker")
        if (m := g.dependency(a, "memory")) is not None:
            memory = g.require(m, ("memory.session",), "memory")
        if (lt := g.dependency(a, "longterm")) is not None:
            longterm = g.require(lt, ("memory.longterm",), "long-term memory")
    if agent is not None:
        _check_agent(g, agent)
    for llm in (model, *fallbacks):
        _check_config(g, llm, ("modelId", "baseUrl") if llm and llm.component == "model.openai-compatible" else ("modelId",))
    _check_config(g, embedder, _embedder_keys(embedder))
    _check_config(g, vector, ("collection",))
    _check_config(g, reranker, ("baseUrl", "modelId"))
    for tk in toolkits:
        _check_config(g, tk, ("baseUrl",))
        if not tk.config.get("allowedTools"):
            g.reasons.append({"node": tk.qid, "reason": f"'{tk.qid}': allow at least one tool (Discover tools in the inspector)"})
    if toolkits and agent and int(agent.config.get("maxToolCalls") or 0) == 0:
        g.reasons.append({"node": agent.qid, "reason": f"'{agent.qid}': maxToolCalls is 0, so its toolkit could never be used"})
    if output_guard and output_guard.config.get("requireCitations", True) and retrieval is None and not toolkits:
        g.reasons.append(
            {
                "node": output_guard.qid,
                "reason": f"'{output_guard.qid}': requireCitations needs a retriever or a toolkit on the agent "
                "(turn it off for a model-only assistant)",
            }
        )
    if g.reasons or not (entry and agent and response and model):
        raise NotRunnable(g.reasons or [{"node": "", "reason": "incomplete serving path"}])

    path_nodes = (entry, agent, response, model, retrieval, vector, embedder, memory, reranker, input_guard, output_guard)
    used = {p.qid for p in (*path_nodes, *toolkits, *fallbacks, longterm) if p}
    budget = _eval_budget(stack)
    evaluation = _evaluation(g, model)
    if evaluation is not None:
        evaluation = replace(evaluation, daily_budget_usd=budget)
    not_executed = []
    for qid, fn in sorted(g.flat.nodes.items()):
        if qid in used:
            continue
        if evaluation and qid in (evaluation.evaluator.qid, evaluation.judge.qid if evaluation.judge else None):
            continue
        comp = component_id(fn.node.componentRef)
        why = (
            "runs in the ingestion pipeline (Knowledge panel)" if comp in INGESTION_COMPONENTS else "not on the request path; not executed"
        )
        not_executed.append({"node": qid, "component": comp, "reason": why})
    return ServingPlan(
        entry,
        agent,
        response,
        model,
        retrieval,
        vector,
        embedder,
        memory,
        not_executed,
        g.defaults,
        tuple(toolkits),
        input_guard,
        output_guard,
        evaluation,
        budget,
        reranker,
        tuple(fallbacks),
        longterm,
    )


def _fallbacks(g: _Graph, agent_qid: str, model: PlanNode | None) -> list[PlanNode]:
    """The models on the agent's fallback port, in `fallbackOrder` (ADR-0039). Edges have no order, so with more than
    one the order must be given; a list that does not match the connected models blocks instead of guessing."""
    found: list[PlanNode] = []
    for qid in dict.fromkeys(g.dependencies(agent_qid, "fallback")):
        if (node := g.require(qid, MODEL_COMPONENTS, "fallback model")) is not None:
            found.append(node)
    if model is not None and any(n.qid == model.qid for n in found):
        g.reasons.append({"node": agent_qid, "reason": f"'{model.qid}' is the agent's model and its fallback: connect another model"})
    order = [str(q) for q in (g.node(agent_qid).node.config.get("fallbackOrder") or [])]
    if len(found) < 2 and not order:
        return found
    by_qid = {n.qid: n for n in found}
    if sorted(order) != sorted(by_qid):
        connected = ", ".join(sorted(by_qid)) or "none"
        why = f"'{agent_qid}': fallbackOrder must list each model on the fallback port once ({connected})"
        g.reasons.append({"node": agent_qid, "reason": why})
        return found
    return [by_qid[q] for q in order]


def _eval_budget(stack: StackSpec) -> float | None:
    """runtime.maxDailyEvaluationCostUsd: a number >= 0, or unset/null for no budget (ADR-0026)."""
    raw = stack.runtime.get("maxDailyEvaluationCostUsd")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | float) or raw < 0:
        raise NotRunnable([{"node": "", "reason": "runtime.maxDailyEvaluationCostUsd must be a number >= 0 or null"}])
    return float(raw)


def _evaluation(g: _Graph, model: PlanNode | None = None) -> EvaluationPlan | None:
    """The first enabled evaluator.bundle; its judge is the model node on its `judge` port."""
    evaluators = [
        q for q, fn in sorted(g.flat.nodes.items()) if fn.node.enabled and component_id(fn.node.componentRef) == "evaluator.bundle"
    ]
    if not evaluators:
        return None
    qid = evaluators[0]
    node = PlanNode.of(g.node(qid))
    metrics = [str(m) for m in node.config.get("metrics") or []]
    judged = tuple(m for m in metrics if m in judging.ONLINE_METRICS)
    every = tuple(m for m in metrics if m in judging.MEASURED_ON_EVERY_RUN)
    not_measured = {m: judging.NOT_MEASURED[m] for m in metrics if m in judging.NOT_MEASURED}
    if "cost" in not_measured and model is not None:  # estimated from the dated price table (ADR-0022)
        kind = MODEL_KINDS.get(component_id(model.component))
        model_id = str(model.config.get("modelId") or "")
        if pricing.has_price(kind, model_id):
            del not_measured["cost"]
            every += ("cost",)
        else:
            not_measured["cost"] = f"no price for {kind}/{model_id} in price table {pricing.table().version}"
    judge, self_judged, problem = _judge(g, qid, model)
    rate = float(node.config.get("sampleRate") or 0)
    connected = any(e.target.node == qid and e.target.port == "online" for e in g.flat.edges)
    reason = None
    if rate <= 0:
        reason = "sampleRate is 0"
    elif not connected:
        reason = "its online input is not connected"
    elif not judged:
        reason = "no judged metric (faithfulness, answer_relevance) is selected"
    elif judge is None:
        reason = problem or "no judge model is connected to its judge port"
    return EvaluationPlan(node, judge, reason is None, rate, judged, every, not_measured, reason, self_judged, problem)


def _judge(g: _Graph, evaluator: str, model: PlanNode | None) -> tuple[PlanNode | None, bool, str | None]:
    """The evaluator's judge (ADR-0023): the model on its judge port, which must not be set to the answering model.
    With nothing on the port, or a judge whose model is left empty and defaults to the answering model, the answering
    model judges, marked self-judged. Returns (judge, self_judged, problem)."""
    judge_qid = g.dependency(evaluator, "judge")
    fn = g.node(judge_qid) if judge_qid is not None else None
    if fn is None or not fn.node.enabled or component_id(fn.node.componentRef) not in MODEL_COMPONENTS:
        if model is None:
            return None, False, None
        return replace(model, config=dict(model.config), credential_refs=dict(model.credential_refs)), True, None
    judge = PlanNode.of(fn)
    model_set = judge.config.get("modelId") not in (None, "")  # chosen by the user, not the documented default
    keys = ("modelId", "baseUrl") if judge.component == "model.openai-compatible" else ("modelId",)
    before = len(g.reasons)
    _check_config(g, judge, keys)  # an empty modelId takes the documented default, like the answering model
    if len(g.reasons) > before:  # never blocks the run: judging is off instead
        problem = "; ".join(r["reason"] for r in g.reasons[before:])
        del g.reasons[before:]
        return None, False, problem
    if model is not None and same_model(judge, model):
        if not model_set and judge.qid != model.qid:  # the judge's model was never filled in: the fallback, labelled
            return judge, True, None
        return (
            None,
            False,
            (
                f"the judge '{judge.qid}' is the answering model ({judge.component} {judge.config.get('modelId') or ''}): "
                "a model judging its own answers favours them; set a different model, or clear the judge's model (or "
                "disconnect it) to let the answering model judge, labelled self-judged"
            ),
        )
    return judge, False, None


def same_model(a: PlanNode, b: PlanNode) -> bool:
    """The same node, or the same component and model id (and endpoint, for an OpenAI-compatible server)."""
    if a.qid == b.qid:
        return True
    if a.component != b.component or str(a.config.get("modelId") or "") != str(b.config.get("modelId") or ""):
        return False
    if a.component == "model.openai-compatible":
        return str(a.config.get("baseUrl") or "").rstrip("/") == str(b.config.get("baseUrl") or "").rstrip("/")
    return True


def compile_ingestion(stack: StackSpec, registry: Registry) -> IngestionPlan:
    g = _Graph(stack, registry)
    indexers = [q for q, fn in g.flat.nodes.items() if component_id(fn.node.componentRef) == "ingestion.indexer"]
    if not indexers:
        raise NotRunnable([{"node": "", "reason": "the architecture has no ingestion pipeline (ingestion.indexer)"}])
    ix = indexers[0]
    indexer = g.require(ix, ("ingestion.indexer",), "indexer")
    chunk_src = g.data_sources(ix, "chunks")
    chunker = g.require(chunk_src[0] if chunk_src else None, CHUNKER_CHOICES, "chunker")
    parser_src = g.data_sources(chunk_src[0], "parsed") if chunk_src else []
    parser = g.require(parser_src[0] if parser_src else None, PARSER_COMPONENTS, "parser")
    if parser is not None and parser.component == "parser.http":
        _check_config(g, parser, ("baseUrl", "mimeTypes"))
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


class Toolkit(Protocol):
    """A connected toolkit (see iakare_runtime.tools.mcp_toolkit.McpToolkit); policy checks live inside it."""

    qid: str

    async def tools(self) -> list[ToolDef]: ...

    def knows(self, name: str) -> bool: ...

    def needs_confirmation(self, name: str) -> bool: ...

    def schema_hash(self, name: str) -> str | None: ...

    def bind(self, name: str, values: dict[str, str | None]) -> dict[str, Any] | str: ...

    def check(self, call: ToolCall, bound: dict[str, Any] | None = None) -> str | None: ...

    def arguments(self, call: ToolCall, bound: dict[str, Any]) -> dict[str, Any] | None: ...

    async def call(self, call: ToolCall, bound: dict[str, Any] | None = None, *, confirmed: bool = False) -> ToolOutcome: ...


class Retriever(Protocol):
    async def query(self, alias: str, vector: list[float], *, top_k: int, principal: str) -> list[Any]: ...

    async def query_hybrid(
        self, alias: str, vector: list[float], text: str, *, limit: int, principal: str, with_vectors: bool = False
    ) -> list[Any]: ...


class Reranker(Protocol):
    async def rerank(self, query: str, texts: list[str], *, timeout_s: float | None = None) -> list[float]: ...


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
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str = "answered"  # answered | no_evidence | max_steps | blocked | withheld | action_refused | cost_limit
    guardrails: list[dict[str, Any]] = field(default_factory=list)
    instructions_hash: str | None = None
    pending_action: dict[str, Any] | None = None  # waiting for the user's confirmation (ADR-0017)
    action: dict[str, Any] | None = None  # the user's decision on a pending action in this request, and its outcome
    # Every tool call with the model's arguments, for evaluation assertions only (ADR-0018). In memory: the API never
    # returns it and nothing stores it.
    observed_calls: list[dict[str, Any]] = field(default_factory=list)
    # What the model received, as sent (after the design's redaction): for a judge (ADR-0021). In memory only.
    sent_question: str = ""
    evidence: list[str] = field(default_factory=list)
    # The previous exchange of the session (question, answer) as remembered: context for a judge (ADR-0025). In memory.
    previous: tuple[str, str] | None = None
    # Verified passages in rank order ({documentId, filename}), None when the design does not retrieve. In memory only.
    retrieved: list[dict[str, Any]] | None = None


Clock = Callable[[], datetime]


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
            span.attributes.update(exc.diagnostics())
            raise
        finally:
            span.duration_ms = round((time.perf_counter() - self.t0) * 1000 - span.start_ms, 1)


_DEADLINE_SLACK_S = 0.05


def _spent(tracer: Tracer, kind: str | None) -> float | None:
    """Estimated cost of the run's model calls so far (ADR-0026); None when a call cannot be priced."""
    spans = [{"name": s.name, "status": s.status, "attributes": s.attributes} for s in tracer.spans]
    return pricing.run_cost(kind, spans).usd


def _timeout_s(node: PlanNode, deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeFailure(ErrorCode.timeout, "deadline exceeded", agent_deadline=True)
    return min(remaining, int(node.config.get("timeoutMs") or 30000) / 1000)


OnDelta = Callable[[str], Awaitable[None]]
OnTool = Callable[[dict[str, Any]], Awaitable[None]]
STEP_LIMIT_ANSWER = replies.text("step_limit")  # English; the agent's language comes from messages (ADR-0024)


MODEL_RETRY_DELAY_S = 1.5
FALLBACK_TRIGGERS = ("timeout", "rate_limited", "unavailable")
FALLBACK_MIN_S = 1.0  # a fallback model is not started with less time than this left before the deadline


@dataclass(frozen=True)
class _Link:
    """One model the agent may call: the main one first, then its fallbacks (ADR-0039)."""

    node: PlanNode
    provider: Provider
    kind: str | None


def _model_chain(ctx: _Context) -> list[_Link]:
    nodes = (ctx.plan.model, *ctx.plan.fallbacks)
    providers = (ctx.model_provider, *ctx.fallback_providers)
    return [_Link(n, p, MODEL_KINDS.get(component_id(n.component))) for n, p in zip(nodes, providers, strict=True)]


async def _generate_with_fallback(
    chain: list[_Link],
    start: int,
    build: Callable[[_Link], ChatRequest],
    on_delta: OnDelta | None,
    deadline: float,
    tracer: Tracer,
    triggers: frozenset[str],
    **attrs: Any,
) -> tuple[Completion, int]:
    """Call the model at `start`; on a failure in `triggers`, before any text was streamed and with time left, call
    the next one. Each call is its own `model.generate` span on its own node, with the provider that priced it. The
    last model keeps the single retry of `_generate_once_more`; earlier ones hand over at once, which is faster."""
    i = start
    while True:
        link, last = chain[i], i == len(chain) - 1
        request = build(link)
        sent: list[str] = []

        async def sink(text: str, out: list[str] = sent) -> None:
            out.append(text)
            if on_delta is not None:
                await on_delta(text)

        def call(link: _Link = link, request: ChatRequest = request, last: bool = last) -> Awaitable[Completion]:
            if last:
                return _generate_once_more(link.provider, request, on_delta, deadline, tracer)
            return _generate(link.provider, request, sink if on_delta else None)

        extra = {"fallbackFrom": chain[i - 1].node.qid} if i > start else {}
        try:
            completion = await tracer.span("model.generate", link.node.qid, call, model=request.model, provider=link.kind, **attrs, **extra)
            return completion, i
        except RuntimeFailure as exc:
            left = deadline - time.monotonic()
            if last or sent or exc.agent_deadline or exc.code.value not in triggers or left < FALLBACK_MIN_S:
                raise
            tracer.spans[-1].attributes["fallbackTo"] = chain[i + 1].node.qid
            i += 1


async def _generate_once_more(
    provider: Provider, request: ChatRequest, on_delta: OnDelta | None, deadline: float, tracer: Tracer
) -> Completion:
    """One retry of a model call that failed with a retryable error (503, 429, timeout) before any text was streamed
    and with time left before the deadline. A model call has no side effects: tools only run through the platform."""
    sent: list[str] = []

    async def sink(text: str) -> None:
        sent.append(text)
        if on_delta is not None:
            await on_delta(text)

    try:
        return await _generate(provider, request, sink if on_delta else None)
    except RuntimeFailure as exc:
        left = deadline - time.monotonic()
        if not exc.retryable or sent or left <= MODEL_RETRY_DELAY_S + 1:
            raise
        tracer.spans[-1].attributes.update(retried=exc.code.value, attempts=2, firstFailure=exc.diagnostics())
        await asyncio.sleep(MODEL_RETRY_DELAY_S)
        return await _generate(provider, replace(request, timeout_s=min(request.timeout_s, left - MODEL_RETRY_DELAY_S)), on_delta)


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


async def _now[V](value: V) -> V:
    return value


@dataclass
class _Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None

    def add(self, c: Completion) -> None:
        if c.input_tokens is not None:
            self.input_tokens = (self.input_tokens or 0) + c.input_tokens
        if c.output_tokens is not None:
            self.output_tokens = (self.output_tokens or 0) + c.output_tokens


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
    toolkits: list[Toolkit] | None = None,
    tracer: Tracer | None = None,
    on_delta: OnDelta | None = None,
    on_tool: OnTool | None = None,
    clock: Clock | None = None,
    actions: ActionStore | None = None,
    session_values: dict[str, str] | None = None,
    decision: Decision | None = None,
    execute_writes: bool = True,
    reranker: Reranker | None = None,
    fallback_providers: list[Provider] | None = None,
    facts: longterm.FactStore | None = None,
) -> InvokeResult:
    """Run one request. With on_delta, answer text is pushed as it is generated (streaming providers) or once;
    on_tool receives one event per tool call (name, status, duration; never arguments or results).
    With execute_writes=False (an evaluation without a sandbox, ADR-0018) a confirmed write is simulated: recorded,
    never sent to the tool."""
    tracer = tracer or Tracer()
    deadline_ms = int(plan.agent.config.get("deadlineMs") or 30000)
    deadline = time.monotonic() + deadline_ms / 1000
    now = (clock or (lambda: datetime.now(UTC)))().astimezone(agent_zone(plan.agent.config))
    ctx = _Context(
        plan,
        principal,
        session_id,
        model_provider,
        embed_provider,
        retriever,
        knowledge,
        memory,
        now,
        actions,
        dict(session_values or {}),
        execute_writes,
        reranker=reranker,
        fallback_providers=tuple(fallback_providers or ()),
        facts=facts,
    )
    if len(ctx.fallback_providers) != len(plan.fallbacks):
        raise RuntimeFailure(ErrorCode.unavailable, "the design has fallback models but they were not provided", retryable=False)
    try:
        async with asyncio.timeout(deadline_ms / 1000):
            return await _run(ctx, question, toolkits or [], tracer, deadline, on_delta, on_tool, decision)
    except TimeoutError:
        raise RuntimeFailure(ErrorCode.timeout, f"deadline of {deadline_ms} ms exceeded", agent_deadline=True) from None
    except RuntimeFailure as exc:
        # A call cut short because the run's deadline was spent (its timeout is the time left) is the agent's deadline.
        if exc.code == ErrorCode.timeout and time.monotonic() >= deadline - _DEADLINE_SLACK_S:
            exc.agent_deadline = True
        raise


@dataclass(frozen=True)
class _Context:
    plan: ServingPlan
    principal: str
    session_id: str | None
    model_provider: Provider
    embed_provider: Provider | None
    retriever: Retriever | None
    knowledge: Knowledge | None
    memory: Memory | None
    now: datetime  # in the agent's time zone
    actions: ActionStore | None = None
    session_values: dict[str, str] = field(default_factory=dict)  # given by the channel, bound to tool arguments
    execute_writes: bool = True
    observed: list[dict[str, Any]] = field(default_factory=list)  # see InvokeResult.observed_calls
    # The verified passages in rank order (document id, file name): for label-based retrieval metrics. In memory only.
    retrieved: list[dict[str, Any]] = field(default_factory=list)
    reranker: Reranker | None = None
    fallback_providers: tuple[Provider, ...] = ()  # one per plan.fallbacks, same order (ADR-0039)
    facts: longterm.FactStore | None = None  # long-term memory store (ADR-0041)
    # Scrubs text before it leaves for a provider when the input guard redacts (set by _run); identity otherwise.
    scrub: Callable[[str], str] = field(default=lambda text: text)


def _values(ctx: _Context, action_id: str | None = None) -> dict[str, str | None]:
    """What `boundArguments` may refer to: session values, the agent's time zone and the pending action's id."""
    out: dict[str, str | None] = {f"session.{k}": v for k, v in ctx.session_values.items()}
    out["agent.timezone"] = str(ctx.plan.agent.config.get("timezone") or "UTC")
    out["action.id"] = action_id
    return out


TOOL_RESULT_WITHHELD = "Tool result withheld by the input guardrail: it contained prompt-injection signals (ADR-0044)."
PENDING_NOTE = (
    "Not executed. The platform stored this call ({tool} with {arguments}) as a pending action that runs only after "
    "the user explicitly confirms it; the user is shown a confirm button. Tell the user in plain words what will be "
    "done, with the details that matter to them (what, when, where), and ask them to confirm or decline, without the "
    "tool's or the arguments' names. Do not say that it is done."
)

DECLINED_NOTE = (
    "The user declined the pending action ({tool}); nothing was done. The message above is that decision: a word such "
    "as 'cancel' in it refers to that proposal, not to anything that already exists, so do not look for something to "
    "cancel. Say briefly that it was not done and, unless the message asks for something else, ask what they want."
)


async def _propose(ctx: _Context, tk: Toolkit, call: ToolCall, tracer: Tracer) -> tuple[PendingAction | None, str | None]:
    """Store a write call as a pending action; (None, reason) when it is refused before that."""
    if ctx.actions is None or not ctx.session_id:
        return None, "a write tool needs a conversation (session) in which the user can confirm it"
    action_id = new_action_id()
    bound = tk.bind(call.name, _values(ctx, action_id))
    if isinstance(bound, str):
        return None, bound
    if (reason := tk.check(call, bound)) is not None:
        return None, reason
    args = tk.arguments(call, {}) or {}
    schema = tk.schema_hash(call.name) or ""
    ttl = int(ctx.plan.agent.config.get("confirmationTtlSeconds") or DEFAULT_TTL_SECONDS)
    action = PendingAction(
        action_id,
        ctx.session_id,
        tk.qid,
        call.name,
        args,
        arguments_hash(tk.qid, call.name, args, schema),
        schema,
        ctx.now,
        ctx.now + timedelta(seconds=ttl),
    )
    store = ctx.actions

    async def save() -> None:
        store.propose(action)

    await tracer.span("action.propose", tk.qid, save, tool=call.name, expiresInS=ttl)
    return action, None


async def _decide(
    ctx: _Context, decision: Decision, toolkits: list[Toolkit], tracer: Tracer, scrub: Callable[[str], str]
) -> tuple[str, dict[str, Any], dict[str, Any] | None]:
    """Apply the user's decision: (note for the model, outcome for the result, tool-log entry when a tool ran)."""
    store, session_id = ctx.actions, ctx.session_id
    if store is None or not session_id:
        raise RuntimeFailure(ErrorCode.invalid_input, "a decision on an action needs a session")
    action_id = decision.action_id
    if action_id is None:
        pending = store.pending(session_id, ctx.now)
        action_id = pending[0].id if len(pending) == 1 else ""
    verb = "confirmed" if decision.approve else "declined"
    claimed = store.claim(action_id, session_id, ctx.now, approve=decision.approve)
    if isinstance(claimed, str):
        result = {"id": action_id or None, "decision": verb, "status": "refused", "reason": claimed}
        return f"The user {verb} a pending action, but nothing was done: {claimed}.", result, None
    result = {"id": claimed.id, "tool": claimed.tool, "decision": verb, "status": "rejected", "reason": None}
    if not decision.approve:
        return DECLINED_NOTE.format(tool=claimed.tool), result, None
    tk = next((t for t in toolkits if t.qid == claimed.toolkit), None)
    problem: str | None = None
    bound: dict[str, Any] | str = {}
    if tk is None or tk.schema_hash(claimed.tool) is None:
        problem = "the tool is no longer offered"
    elif tk.schema_hash(claimed.tool) != claimed.schema_hash:
        problem = "the tool changed since the action was proposed"
    elif arguments_hash(claimed.toolkit, claimed.tool, claimed.arguments, claimed.schema_hash) != claimed.arguments_hash:
        problem = "the stored action does not match its hash"
    elif isinstance(bound := tk.bind(claimed.tool, _values(ctx, claimed.id)), str):
        problem = bound
    if problem is not None or tk is None or isinstance(bound, str):
        store.finish(claimed.id, "failed", problem)
        result |= {"status": "failed", "reason": problem}
        return f"The user confirmed the pending action ({claimed.tool}), but it was NOT executed: {problem}.", result, None
    if not ctx.execute_writes:
        reason = "evaluation without a sandbox: the write was not sent"
        store.finish(claimed.id, "simulated", reason)
        await tracer.span("action.simulate", tk.qid, lambda: _now(None), tool=claimed.tool)
        result |= {"status": "simulated", "reason": reason}
        sim = {"step": 0, "tool": claimed.tool, "toolkit": tk.qid, "status": "simulated", "reason": reason}
        sim |= {"durationMs": 0.0, "actionId": claimed.id, "confirmed": True}
        ctx.observed.append(_observed(claimed.tool, "simulated", claimed.arguments, write=True, confirmed=True))
        note = (
            f"The user confirmed the pending action ({claimed.tool}). This is a test run without a sandbox: it was NOT "
            "carried out and has no result. Tell the user it was confirmed but not carried out in this test."
        )
        return note, result, sim
    toolkit = tk
    call = ToolCall(claimed.id, claimed.tool, dict(claimed.arguments))
    outcome = await tracer.span("action.execute", tk.qid, lambda: toolkit.call(call, bound, confirmed=True), tool=claimed.tool)
    tracer.spans[-1].status = "ok" if outcome.status == "ok" else outcome.status
    tracer.spans[-1].attributes.update(result=outcome.status, reason=outcome.reason)
    status = "executed" if outcome.status == "ok" else "failed"
    store.finish(claimed.id, status, outcome.reason)
    result |= {"status": status, "reason": outcome.reason}
    entry = {
        "step": 0,
        "tool": claimed.tool,
        "toolkit": tk.qid,
        "status": outcome.status,
        "reason": outcome.reason,
        "durationMs": outcome.duration_ms,
        "actionId": claimed.id,
        "confirmed": True,
    }
    ctx.observed.append(_observed(claimed.tool, outcome.status, claimed.arguments, write=True, confirmed=True))
    content = scrub(outcome.content)
    if outcome.status == "ok":
        note = f"The user confirmed the pending action ({claimed.tool}) and it was executed. Result (data): {content}"
    elif outcome.status == "timeout":
        note = f"The user confirmed the pending action ({claimed.tool}), but the result is unknown (timeout). Suggest checking it."
    else:
        note = f"The user confirmed the pending action ({claimed.tool}), but it failed: {content}"
    return note, result, entry


async def _retrieve(ctx: _Context, question: str, tracer: Tracer, deadline: float) -> list[rag.Source] | None:
    """Sources this principal may read; None when the knowledge base has no active index yet."""
    plan = ctx.plan
    if not (plan.retrieval and plan.vector and plan.embedder):
        return []
    knowledge, retriever, embed_provider = ctx.knowledge, ctx.retriever, ctx.embed_provider
    if not (knowledge and retriever and embed_provider):
        raise RuntimeFailure(ErrorCode.unavailable, "retrieval dependencies are not available")
    active = knowledge.active_index(plan.vector.qid)
    if active is None:
        return None
    if active.fingerprint != embedding_fingerprint(plan.embedder.config):
        raise RuntimeFailure(
            ErrorCode.invalid_input, "the embedding model changed since the documents were indexed: reindex the knowledge base"
        )
    emb = plan.embedder
    qvec = (
        await tracer.span(
            "embed.query",
            emb.qid,
            lambda: embed_provider.embed(
                str(emb.config["modelId"]), [question], dimensions=emb.config.get("dimensions"), timeout_s=_timeout_s(emb, deadline)
            ),
        )
    )[0]
    if len(qvec) != active.dimensions:
        raise RuntimeFailure(ErrorCode.invalid_input, "query and index dimensions differ: reindex the knowledge base")
    cfg = plan.retrieval.config
    top_k = int(cfg.get("topK") or 5)
    hybrid = plan.retrieval.component == "retrieval.hybrid"
    use_mmr = hybrid and bool(cfg.get("mmr"))
    if hybrid:
        pool = max(int(cfg.get("candidates") or 20), top_k)
        hits = await tracer.span(
            "retrieve",
            plan.retrieval.qid,
            lambda: retriever.query_hybrid(active.alias, qvec, question, limit=pool, principal=ctx.principal, with_vectors=use_mmr),
            topK=top_k,
            mode="hybrid",
            candidates=pool,
        )
    else:
        hits = await tracer.span(
            "retrieve", plan.retrieval.qid, lambda: retriever.query(active.alias, qvec, top_k=top_k, principal=ctx.principal), topK=top_k
        )
    retrieve_span = tracer.spans[-1]
    # Verify against the database: only chunks of active documents this principal may read (defence in depth).
    records = knowledge.chunks(plan.vector.qid, [h.id for h in hits], ctx.principal)
    verified = [h for h in hits if h.id in records]
    candidates = [
        rag.Source(0, h.id, records[h.id].document_id, records[h.id].filename, records[h.id].page, h.score, records[h.id].text)
        for h in verified
    ]
    if hybrid and candidates:
        vectors = [getattr(h, "vector", None) for h in verified]
        candidates = await _rerank_and_diversify(ctx, question, candidates, vectors, tracer, deadline)
    ctx.retrieved[:] = [{"documentId": c.document_id, "filename": c.filename} for c in candidates]
    sources = rag.assemble(candidates, plan.retrieval.config.get("tokenBudget"))
    retrieve_span.attributes.update(hits=len(hits), verified=len(verified), used=len(sources))
    return sources


async def _rerank_and_diversify(
    ctx: _Context, question: str, candidates: list[rag.Source], vectors: list[list[float] | None], tracer: Tracer, deadline: float
) -> list[rag.Source]:
    """Hybrid retrieval after fusion (ADR-0038): rerank the pool with the cross-encoder when one is connected, then
    keep topK by relevance, or by maximal marginal relevance when mmr is on."""
    plan = ctx.plan
    assert plan.retrieval is not None
    cfg = plan.retrieval.config
    top_k = int(cfg.get("topK") or 5)
    relevance = [c.score for c in candidates]
    if plan.reranker is not None and ctx.reranker is not None:
        node, reranker = plan.reranker, ctx.reranker
        texts = [ctx.scrub(c.text) for c in candidates]
        relevance = await tracer.span(
            "rerank",
            node.qid,
            lambda: reranker.rerank(question, texts, timeout_s=_timeout_s(node, deadline)),
            model=str(node.config.get("modelId") or ""),
            passages=len(texts),
        )
    elif plan.reranker is not None:
        raise RuntimeFailure(ErrorCode.unavailable, "the reranker is not available")
    if cfg.get("mmr"):
        order = rag.mmr(relevance, vectors, top_k, float(cfg.get("mmrLambda", 0.7)))
    else:
        order = sorted(range(len(candidates)), key=lambda i: (-relevance[i], i))[:top_k]
    return [replace(candidates[i], score=float(relevance[i])) for i in order]


async def _longterm(ctx: _Context, tracer: Tracer) -> tuple[Toolkit | None, list[longterm.Fact]]:
    """The customer's confirmed facts and the tool to propose a new one (ADR-0041). Without a customer in the
    session values the memory is not used: never someone else's facts, never a guess."""
    node, store = ctx.plan.longterm, ctx.facts
    if node is None:
        return None, []
    if store is None:
        raise RuntimeFailure(ErrorCode.unavailable, "long-term memory is in the design but its store is not available")
    subject = longterm.subject_of(node.config, ctx.session_values)
    if subject is None or not ctx.session_id:
        await tracer.span("memory.longterm", node.qid, lambda: _now(None), used=False)
        return None, []
    known = await tracer.span("memory.longterm", node.qid, lambda: _now(store.facts(subject, ctx.now)), used=True)
    tracer.spans[-1].attributes["facts"] = len(known)
    return longterm.MemoryToolkit(node.qid, store, subject, node.config, ctx.now), known


async def _offer_tools(toolkits: list[Toolkit], tracer: Tracer) -> tuple[list[ToolDef], dict[str, Toolkit]]:
    """Discover every toolkit (policy applied inside); a name offered by two toolkits is offered only once."""
    defs: list[ToolDef] = []
    owner: dict[str, Toolkit] = {}
    for tk in toolkits:
        offered = await tracer.span("tools.discover", tk.qid, tk.tools)
        collisions = [d.name for d in offered if d.name in owner]
        for d in offered:
            if d.name not in owner:
                owner[d.name] = tk
                defs.append(d)
        tracer.spans[-1].attributes.update(offered=[d.name for d in offered if d.name not in collisions], collisions=collisions)
    return defs, owner


async def _call_tool(
    ctx: _Context, call: ToolCall, owner: dict[str, Toolkit], toolkits: list[Toolkit], budget_left: bool, tracer: Tracer
) -> tuple[ToolOutcome | None, str, str | None, str | None]:
    """(outcome, status, reason, toolkit). Refusals are decided before any network: here (budget, unknown name) or in
    the toolkit that discovered the name (its policy reason)."""
    if not budget_left:
        return None, "blocked", "tool call budget of the agent is exhausted", None
    tk = owner.get(call.name) or next((t for t in toolkits if t.knows(call.name)), None)
    if tk is None:
        return None, "blocked", "unknown tool", None
    bound = tk.bind(call.name, _values(ctx))
    if isinstance(bound, str):
        return None, "blocked", bound, tk.qid
    outcome = await tracer.span("tool.call", tk.qid, lambda: tk.call(call, bound), tool=call.name, agent=ctx.plan.agent.qid)
    tracer.spans[-1].status = "ok" if outcome.status == "ok" else outcome.status
    tracer.spans[-1].attributes.update(
        result=outcome.status, reason=outcome.reason, outputBytes=outcome.output_bytes, truncated=outcome.truncated
    )
    return outcome, outcome.status, outcome.reason, tk.qid


async def _run(
    ctx: _Context,
    question: str,
    toolkits: list[Toolkit],
    tracer: Tracer,
    deadline: float,
    on_delta: OnDelta | None,
    on_tool: OnTool | None,
    decision: Decision | None = None,
) -> InvokeResult:
    plan = ctx.plan
    raw_question = question
    model_id = str(plan.model.config.get("modelId"))
    language = replies.language_of(plan.agent.config)
    guard_log: list[dict[str, Any]] = []
    if plan.input_guard:
        check = guardrails.check_input(question, plan.input_guard.config)
        await tracer.span(
            "guardrail.input",
            plan.input_guard.qid,
            lambda: _now(check),
            outcome=check.outcome,
            chars=check.chars,
            signals=list(check.signals),
        )
        guard_log.append(check.record(plan.input_guard.qid))
        if check.outcome == "blocked":
            # Nothing runs and nothing is remembered: no retrieval, no model call, no memory write.
            tracer.spans[-1].status = "blocked"
            if on_delta:
                await on_delta(replies.text("input_blocked", language))
            return InvokeResult(
                replies.text("input_blocked", language),
                [],
                [],
                False,
                model_id,
                None,
                None,
                tracer.spans,
                stop_reason="blocked",
                guardrails=guard_log,
            )

    # Redaction before egress: everything sent to a provider (embedding, model) or kept in memory is scrubbed.
    egress: dict[str, int] = {}
    redact_egress = bool(plan.input_guard and plan.input_guard.config.get("redactPii"))

    def scrub(text: str) -> str:
        if not redact_egress:
            return text
        clean, counts = guardrails.redact_pii(text)
        for kind, n in counts.items():
            egress[kind] = egress.get(kind, 0) + n
        if plan.input_guard and guard_log:
            guard_log[0]["redactions"] = dict(egress)
            input_span = next(sp for sp in tracer.spans if sp.name == "guardrail.input")
            input_span.attributes["redactions"] = dict(egress)
        return clean

    ctx = replace(ctx, scrub=scrub)  # passages sent to a reranker are scrubbed like everything else that leaves
    question = scrub(question)

    # ADR-0044: the design may check retrieved passages and tool results for injection signals too.
    content_guard = guardrails.content_check(plan.input_guard.config) if plan.input_guard else None
    phrases = guardrails.design_phrases(plan.input_guard.config) if plan.input_guard and content_guard else ()

    def record_content() -> None:
        if content_guard is None or not guard_log:
            return
        rec = content_guard.record()
        guard_log[0]["content"] = rec
        input_span = next(sp for sp in tracer.spans if sp.name == "guardrail.input")
        input_span.attributes.update(
            contentChecked=rec["checked"], contentFlagged=rec["flagged"], contentDropped=rec["dropped"], contentSignals=rec["signals"]
        )

    def screen_tool(text: str) -> str:
        """A tool result after the content check: kept, or replaced by a notice when flagged and the design drops."""
        if content_guard is None:
            return text
        found = content_guard.inspect(text, phrases)
        if found and content_guard.action == "drop":
            content_guard.dropped += 1
            text = TOOL_RESULT_WITHHELD
        record_content()
        return text

    history: list[ChatMessage] = []
    if plan.memory and ctx.memory and ctx.session_id:
        cfg = plan.memory.config
        history = ctx.memory.load(
            ctx.session_id, max_messages=int(cfg.get("maxMessages") or 20), ttl_seconds=int(cfg.get("ttlSeconds") or 3600)
        )

    previous = _previous(history)
    memory_tk, known = await _longterm(ctx, tracer)

    def remember(answer: str) -> None:
        # Only the question and the final answer are kept; tool calls and their results are never stored.
        if plan.memory and ctx.memory and ctx.session_id:
            ctx.memory.append(ctx.session_id, [ChatMessage("user", question), ChatMessage("assistant", answer)])

    found = await _retrieve(ctx, question, tracer, deadline)
    sources = found or []
    if content_guard is not None and sources:
        kept: list[rag.Source] = []
        for src in sources:
            if content_guard.inspect(src.text, phrases) and content_guard.action == "drop":
                content_guard.dropped += 1  # left out of the prompt; its number is not reused, so citations stay exact
                continue
            kept.append(src)
        sources = kept
        record_content()
    if plan.retrieval and not sources and not toolkits:
        # No evidence and no tools: answer honestly without calling the model.
        answer = replies.text("no_evidence", language)
        if plan.output_guard:
            out = guardrails.check_output(answer, plan.output_guard.config, grounded=False, exempt=True, language=language)
            await tracer.span("guardrail.output", plan.output_guard.qid, lambda: _now(out), outcome=out.outcome, redactions={})
            guard_log.append(out.record(plan.output_guard.qid))
        if on_delta:
            await on_delta(answer)
        remember(answer)
        return InvokeResult(
            answer,
            [],
            [],
            True,
            model_id,
            None,
            None,
            tracer.spans,
            stop_reason="no_evidence",
            guardrails=guard_log,
            retrieved=list(ctx.retrieved),
        )

    if memory_tk is not None:
        toolkits = [*toolkits, memory_tk]
    tool_defs, owner = await _offer_tools(toolkits, tracer) if toolkits else ([], {})
    tool_log: list[dict[str, Any]] = []
    note: str | None = None
    action_result: dict[str, Any] | None = None
    if decision is None and ctx.actions and ctx.session_id and plan.agent.config.get("confirmByReply", True):
        said = reply_decision(raw_question)
        if said is not None and len(ctx.actions.pending(ctx.session_id, ctx.now)) == 1:
            decision = Decision(said)
    if decision is not None:
        note, action_result, entry = await _decide(ctx, decision, toolkits, tracer, lambda text: screen_tool(scrub(text)))
        if entry is not None:
            tool_log.append(entry)
            if on_tool:
                await on_tool(entry)
        if action_result["status"] == "refused":
            # Nothing was applied (no such action, expired, already handled): a fixed reply in the agent's language,
            # without a model call that could answer "not in the documents" or claim the action happened (ADR-0024).
            answer = replies.text(replies.refusal_key(str(action_result["reason"] or "")), language)
            if plan.output_guard:
                out = guardrails.check_output(answer, plan.output_guard.config, grounded=False, exempt=True, language=language)
                await tracer.span("guardrail.output", plan.output_guard.qid, lambda: _now(out), outcome=out.outcome, redactions={})
                guard_log.append(out.record(plan.output_guard.qid))
            if on_delta:
                await on_delta(answer)
            remember(answer)
            return InvokeResult(
                answer,
                [],
                [],
                False,
                model_id,
                None,
                None,
                tracer.spans,
                tool_log,
                "action_refused",
                guard_log,
                action=action_result,
                retrieved=list(ctx.retrieved) if plan.retrieval else None,
            )
    # With afterDecline "ask" (the default), a "no" never ends in a new proposal in the same turn: write tools are not
    # offered, and a call to one is refused. "allowNewProposal" lets the agent offer another write, still confirmed.
    declined = (
        action_result is not None
        and action_result["status"] == "rejected"
        and plan.agent.config.get("afterDecline", "ask") != "allowNewProposal"
    )
    if declined:
        tool_defs = [d for d in tool_defs if not owner[d.name].needs_confirmation(d.name)]
    instructions = plan.agent.config.get("instructions")
    system = rag.agent_system(
        rag.system_prompt(retrieval=plan.retrieval is not None, tools=bool(tool_defs), sources=bool(sources), language=language),
        instructions=instructions,
        now=ctx.now,
    )
    if known:
        # Facts go to the model provider like everything else: the input guardrail's redaction applies to them too.
        system += "\n\n" + longterm.prompt_block([replace(f, text=scrub(f.text)) for f in known])
    prompt_hash = rag.instructions_hash(instructions)
    prompt_sources = [replace(src, text=scrub(src.text)) for src in sources] if redact_egress else sources
    content = rag.user_message(question, prompt_sources) if plan.retrieval else question
    evidence = [f"source [{s.n}] {s.filename} p.{s.page}: {s.text}" for s in prompt_sources]
    if note:
        content += f"\n\n[Platform note, not written by the user: {note}]"
        evidence.append(f"platform note: {note}")
    messages: list[ChatMessage] = [*history, ChatMessage("user", content)]
    max_steps = int(plan.agent.config.get("maxSteps") or 6)
    configured_calls = plan.agent.config.get("maxToolCalls")
    max_calls = 3 if configured_calls is None else int(configured_calls)
    usage = _Usage()
    # ADR-0026: the run's budget is checked after each model call from the dated price table; unpriced fails closed.
    max_cost = plan.agent.config.get("maxCostUsd")
    kind = MODEL_KINDS.get(component_id(plan.model.component))
    chain = _model_chain(ctx)
    for link in chain if max_cost is not None else ():
        if not pricing.has_price(link.kind, str(link.node.config["modelId"])):
            raise RuntimeFailure(
                ErrorCode.unsupported,
                f"maxCostUsd is set but {link.kind}/{link.node.config['modelId']} has no price in table "
                f"{pricing.table().version}: remove the limit or use a priced model",
                retryable=False,
            )
    triggers = frozenset(plan.agent.config.get("fallbackOn") or FALLBACK_TRIGGERS)
    current = 0  # once a fallback answers it serves the rest of the run
    raw_kind = chain[0].kind  # `raw` in the history is echoed only to the provider kind that wrote it
    calls_made = 0
    proposed: PendingAction | None = None
    final: Completion | None = None
    stop_reason = "answered"
    streamed = False

    for step in range(1, max_steps + 1):
        # Tools are offered while budget remains and this is not the last step: the last step must answer.
        # After a write is proposed the model only answers: it has to ask the user, not keep acting.
        offer = tuple(tool_defs) if tool_defs and calls_made < max_calls and step < max_steps and proposed is None else ()

        def build(
            link: _Link, offer: tuple[ToolDef, ...] = offer, messages: list[ChatMessage] = messages, raw_kind: str | None = raw_kind
        ) -> ChatRequest:
            node = link.node
            history = messages if link.kind == raw_kind else [replace(m, raw=None) for m in messages]
            return ChatRequest(
                model=str(node.config["modelId"]),
                system=system,
                messages=list(history),
                max_output_tokens=int(node.config.get("maxOutputTokens") or plan.agent.config.get("maxTokens") or 1024),
                temperature=node.config.get("temperature"),
                timeout_s=_timeout_s(node, deadline),
                reasoning_effort=node.config.get("reasoningEffort"),
                tools=offer,
            )

        # With tools on offer the text may precede a tool call, so it is only streamed once it is known to be final;
        # with an output check it is only sent once checked.
        stream_now = on_delta if not offer and not plan.output_guard else None
        completion, current = await _generate_with_fallback(
            chain, current, build, stream_now, deadline, tracer, triggers, step=step, instructionsHash=prompt_hash
        )
        if chain[current].kind != raw_kind:
            messages = [replace(m, raw=None) for m in messages]
            raw_kind = chain[current].kind
        tracer.spans[-1].attributes.update(
            streamed=bool(stream_now and isinstance(chain[current].provider, StreamingProvider)),
            inputTokens=completion.input_tokens,
            outputTokens=completion.output_tokens,
            toolsOffered=len(offer),
            toolCalls=len(completion.tool_calls) if offer else 0,
        )
        usage.add(completion)
        if max_cost is not None and completion.tool_calls and offer:
            spent = _spent(tracer, kind)
            tracer.spans[-1].attributes.update(spentUsd=spent)
            if spent is None or spent >= float(max_cost):
                stop_reason = "cost_limit"  # the call that crossed it is paid; no further call is made
                break
        if not completion.tool_calls or not offer:
            final, streamed = completion, stream_now is not None
            if completion.tool_calls and not completion.text.strip():
                stop_reason = "max_steps"  # asked for a tool when none was offered any more
            break
        messages.append(ChatMessage("assistant", completion.text, tool_calls=completion.tool_calls, raw=completion.raw))
        for call in completion.tool_calls:
            writer = owner.get(call.name)
            action_id: str | None = None
            reason: str | None
            toolkit_qid: str | None
            if writer is not None and writer.needs_confirmation(call.name):
                outcome, toolkit_qid = None, writer.qid
                if calls_made >= max_calls:
                    status, reason = "blocked", "tool call budget of the agent is exhausted"
                elif proposed is not None:
                    status, reason = "blocked", "one action at a time: the user has to answer the pending one first"
                elif declined:
                    status, reason = "blocked", "the user just declined an action: ask what they want before proposing another"
                else:
                    proposed, reason = await _propose(ctx, writer, call, tracer)
                    status = "pending" if proposed is not None else "blocked"
                    action_id = proposed.id if proposed is not None else None
            else:
                outcome, status, reason, toolkit_qid = await _call_tool(ctx, call, owner, toolkits, calls_made < max_calls, tracer)
            calls_made += 1
            entry = {
                "step": step,
                "tool": call.name,
                "toolkit": toolkit_qid,
                "status": status,
                "reason": reason,
                "durationMs": outcome.duration_ms if outcome else 0.0,
            }
            if action_id:
                entry["actionId"] = action_id
            tool_log.append(entry)
            is_write = writer is not None and writer.needs_confirmation(call.name)
            ctx.observed.append(_observed(call.name, status, call.arguments, write=is_write))
            if on_tool:
                await on_tool(entry)
            if status == "pending" and proposed is not None:
                text = PENDING_NOTE.format(tool=call.name, arguments=json.dumps(proposed.arguments, ensure_ascii=False, sort_keys=True))
            else:
                text = screen_tool(scrub(outcome.content)) if outcome else f"Tool call refused: {reason}."
            evidence.append(f"tool {call.name} ({status}): {text}")
            messages.append(ChatMessage("tool", text, tool_call_id=call.id, tool_name=call.name, is_error=status != "ok"))
    else:
        stop_reason = "max_steps"

    if stop_reason == "cost_limit":
        answer = replies.text("cost_limit", language)
    else:
        answer = final.text if final is not None and final.text.strip() else replies.text("step_limit", language)
        if final is None or not final.text.strip():
            stop_reason = "max_steps"
    used, invalid = rag.cited(answer, sources)
    redact_sources = False
    allow: frozenset[str] = frozenset()
    if plan.output_guard:
        cfg = plan.output_guard.config
        exempt = stop_reason in ("max_steps", "cost_limit") or replies.is_no_evidence(answer)
        # A decision the platform applied (declined, executed, simulated, failed) is a fact the answer can report.
        decided = action_result is not None and action_result["status"] in ("rejected", "executed", "simulated", "failed")
        grounded = bool(used) or decided or any(t["status"] in ("ok", "pending") for t in tool_log)
        out = guardrails.check_output(answer, cfg, grounded=grounded, exempt=exempt, language=language)
        record = out.record(plan.output_guard.qid)
        if out.outcome == "withheld":
            stop_reason, used, invalid = "withheld", [], []
        redact_sources = bool(cfg.get("redactPii")) and out.outcome != "withheld"
        allow = guardrails.allowed_values(cfg)
        if redact_sources:
            for s in used:
                for kind, n in guardrails.redact_pii(s.text, allow)[1].items():
                    record["redactions"][kind] = record["redactions"].get(kind, 0) + n
            if record["redactions"] and record["outcome"] == "allowed":
                record["outcome"] = "redacted"
        await tracer.span(
            "guardrail.output",
            plan.output_guard.qid,
            lambda: _now(out),
            outcome=record["outcome"],
            validCitations=len(used),
            redactions=dict(record["redactions"]),
        )
        if out.outcome == "withheld":
            tracer.spans[-1].status = "withheld"
        guard_log.append(record)
        answer = out.answer
    if on_delta and not streamed:
        await on_delta(answer)
    remember(answer)
    citations = [
        {
            "n": s.n,
            "chunkId": s.chunk_id,
            "documentId": s.document_id,
            "filename": s.filename,
            "page": s.page,
            "score": round(s.score, 4),
            "text": guardrails.redact_pii(s.text, allow)[0] if redact_sources else s.text,
        }
        for s in used
    ]
    no_evidence = bool(plan.retrieval) and replies.is_no_evidence(answer)
    if no_evidence and stop_reason == "answered":
        stop_reason = "no_evidence"
    return InvokeResult(
        answer,
        citations,
        invalid,
        no_evidence,
        str(chain[current].node.config["modelId"]),
        usage.input_tokens,
        usage.output_tokens,
        tracer.spans,
        tool_log,
        stop_reason,
        guard_log,
        prompt_hash,
        _waiting(ctx, proposed),
        action_result,
        list(ctx.observed),
        question,
        evidence,
        previous,
        list(ctx.retrieved) if plan.retrieval else None,
    )


def _previous(history: list[ChatMessage]) -> tuple[str, str] | None:
    """The last remembered exchange (question, answer), for a judge's context (ADR-0025)."""
    for i in range(len(history) - 1, 0, -1):
        if history[i].role == "assistant" and history[i - 1].role == "user":
            return history[i - 1].content, history[i].content
    return None


def _observed(tool: str, status: str, arguments: dict[str, Any] | None, *, write: bool, confirmed: bool = False) -> dict[str, Any]:
    return {
        "tool": tool,
        "status": status,
        "arguments": dict(arguments) if arguments else arguments,
        "write": write,
        "confirmed": confirmed,
    }


def _waiting(ctx: _Context, proposed: PendingAction | None) -> dict[str, Any] | None:
    """The action the user is asked to confirm: the one proposed now, or one still pending from an earlier turn."""
    if proposed is not None:
        return proposed.public()
    if ctx.actions is None or not ctx.session_id:
        return None
    pending = ctx.actions.pending(ctx.session_id, ctx.now)
    return pending[-1].public() if pending else None
