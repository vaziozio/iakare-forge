"""TEST-ONLY fake provider. Never registered in the product; it exists so the pipeline can be tested offline.

Embeddings are a deterministic bag-of-words hash (so related text scores higher); generation cites source [1] when the
prompt contains sources. Nothing here imitates a real model's quality.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import AsyncIterator
from typing import Any

from iakare_core.ir.models import StackSpec
from iakare_core.planner.wizard import WizardInput, build_stack
from iakare_runtime.providers.base import ChatRequest, Completion, ModelInfo

DIM = 256


def embed_text(text: str) -> list[float]:
    vec = [0.0] * DIM
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vec[int(hashlib.sha1(word.encode()).hexdigest(), 16) % DIM] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class FakeProvider:
    name = "fake"

    def __init__(self, answer: str | None = None) -> None:
        self.answer = answer
        self.requests: list[ChatRequest] = []
        self.embedded: list[str] = []

    async def generate(self, request: ChatRequest) -> Completion:
        self.requests.append(request)
        prompt = request.messages[-1].content
        text = self.answer or ("Per the documents: see [1]." if "Sources:" in prompt else "fake reply")
        return Completion(text, request.model, 10, 5, "fake-req")

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        self.embedded += texts
        return [embed_text(t) for t in texts]

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]:
        return [ModelInfo("fake-chat", "Fake chat", ["generate"]), ModelInfo("fake-embed", None, ["embed"])]


class StreamingFake(FakeProvider):
    """TEST-ONLY: the same answers, delivered word by word through the streaming capability."""

    async def generate_stream(self, request: ChatRequest) -> AsyncIterator[str | Completion]:
        full = await self.generate(request)
        for i, word in enumerate(full.text.split(" ")):
            yield word if i == 0 else " " + word
        yield full


def runnable_stack(use_case: str = "docs_qa", memory: bool = False) -> StackSpec:
    """Wizard Lean design with the open decisions filled in, as a user would in the Inspector."""
    spec, _, _ = build_stack(WizardInput(useCase=use_case, modelProvider="gemini", priority="cost"), "lean")  # type: ignore[arg-type]
    for node in spec.nodes:
        if node.componentRef.startswith("model."):
            node.config["modelId"] = "fake-chat"
        if node.componentRef.startswith("embedding."):
            node.config["modelId"] = "fake-embed"
    if not memory:
        spec.nodes = [n for n in spec.nodes if not n.componentRef.startswith("memory.")]
        ids = {n.id for n in spec.nodes}
        spec.edges = [e for e in spec.edges if e.source.node in ids and e.target.node in ids]
    return spec


def stack_document(**kw: Any) -> dict[str, Any]:
    return runnable_stack(**kw).model_dump(mode="json", exclude_none=True)


class ScriptedProvider(FakeProvider):
    """TEST-ONLY: replays a fixed list of completions (text and/or tool calls), one per model call, then repeats the
    last one. Used to drive the agent loop deterministically; it decides nothing."""

    def __init__(self, script: list[Completion]) -> None:
        super().__init__()
        self.script = script

    async def generate(self, request: ChatRequest) -> Completion:
        self.requests.append(request)
        return self.script[min(len(self.requests), len(self.script)) - 1]


def support_stack(base_url: str = "http://mcp.test/mcp", allowed: tuple[str, ...] = ("get_order_status",), **agent: Any) -> StackSpec:
    """Lean support-agent design with its open decisions filled in (toolkit URL and allowlist)."""
    spec = runnable_stack("support_agent")
    for node in spec.nodes:
        if node.componentRef.startswith("toolkit."):
            node.config.update(baseUrl=base_url, allowedTools=list(allowed))
        if node.componentRef.startswith("agent."):
            node.config.update(agent)
    return spec
