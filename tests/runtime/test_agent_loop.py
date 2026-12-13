"""Bounded agent loop (spec 12 acceptance): RAG + a real MCP read tool, stop on limits, refusals visible to the model,
tool errors observable, final answer streamed once, memory without tool traffic. Model replies are TEST-ONLY scripts."""

from __future__ import annotations

import asyncio
from typing import Any

from iakare_mcp_demo.server import build_server
from iakare_runtime import rag
from iakare_runtime.executor import STEP_LIMIT_ANSWER, compile_serving, invoke
from iakare_runtime.providers.base import ChatMessage, Completion, ToolCall
from iakare_runtime.tools.mcp_toolkit import McpToolkit
from tests.runtime.fakes import ScriptedProvider, support_stack
from tests.runtime.test_executor import MemKnowledge, _indexed

ASK = ToolCall("c1", "get_order_status", {"order_id": "A1001"})


def tool_turn(*calls: ToolCall, text: str = "") -> Completion:
    return Completion(text, "fake-chat", 10, 4, tool_calls=calls)


def answer(text: str) -> Completion:
    return Completion(text, "fake-chat", 12, 6)


class MemMemory:
    def __init__(self) -> None:
        self.saved: list[ChatMessage] = []

    def load(self, session_id: str, *, max_messages: int, ttl_seconds: int) -> list[ChatMessage]:
        return list(self.saved)

    def append(self, session_id: str, messages: list[ChatMessage]) -> None:
        self.saved += messages


async def _invoke(registry: Any, provider: ScriptedProvider, question: str, *, stack: Any = None, **kw: Any) -> Any:
    plan = compile_serving(stack or support_stack(), registry)
    index, data = await _indexed()
    from iakare_runtime.factory import embedding_fingerprint

    knowledge = MemKnowledge("alias", embedding_fingerprint(plan.embedder.config), data)
    async with McpToolkit("tools", build_server(), plan.toolkits[0].config) as tk:
        return await invoke(
            plan,
            question,
            principal="alice",
            session_id=kw.pop("session_id", None),
            model_provider=provider,
            embed_provider=provider,
            retriever=index,
            knowledge=knowledge,
            toolkits=[tk],
            **({"memory": None} | kw),
        )


def test_agent_calls_the_read_tool_and_answers(registry):
    provider = ScriptedProvider([tool_turn(ASK), answer("Order A1001 has shipped (from the order tool).")])
    events: list[dict[str, Any]] = []
    deltas: list[str] = []

    async def on_tool(e: dict[str, Any]) -> None:
        events.append(e)

    async def on_delta(t: str) -> None:
        deltas.append(t)

    res = asyncio.run(_invoke(registry, provider, "Where is order A1001?", on_tool=on_tool, on_delta=on_delta))
    assert res.answer.startswith("Order A1001 has shipped") and res.stop_reason == "answered"
    assert res.tool_calls == [
        {
            "step": 1,
            "tool": "get_order_status",
            "toolkit": "tools",
            "status": "ok",
            "reason": None,
            "durationMs": res.tool_calls[0]["durationMs"],
        }
    ]
    assert events == res.tool_calls and deltas == [res.answer]  # final text pushed once, after the tool step
    first, second = provider.requests
    assert [t.name for t in first.tools] == ["get_order_status"] and first.system.startswith(rag.TOOLS_PREAMBLE)
    tool_msg = second.messages[-1]
    assert tool_msg.role == "tool" and tool_msg.tool_call_id == "c1" and '"status": "shipped"' in tool_msg.content
    assert (res.input_tokens, res.output_tokens) == (22, 10)  # summed over both model calls
    names = [s.name for s in res.spans]
    assert names == ["embed.query", "retrieve", "tools.discover", "model.generate", "tool.call", "model.generate"]
    call_span = res.spans[4]
    assert call_span.attributes["tool"] == "get_order_status" and "order_id" not in str(call_span.attributes)  # no arguments in traces


def test_refused_calls_are_returned_to_the_model_as_data(registry):
    calls = (
        ToolCall("w", "cancel_order", {"order_id": "A1001"}),
        ToolCall("u", "rm_rf", {}),
        ToolCall("b", "get_order_status", {"order_id": "nope"}),
    )
    provider = ScriptedProvider([tool_turn(*calls), answer("I cannot cancel orders.")])
    # Even an operator who allowlists the write tool cannot make it run: its declared effect is a write.
    res = asyncio.run(_invoke(registry, provider, "Cancel A1001", stack=support_stack(allowed=("get_order_status", "cancel_order"))))
    assert [c["status"] for c in res.tool_calls] == ["blocked", "blocked", "blocked"]
    assert "write" in res.tool_calls[0]["reason"] and res.tool_calls[1]["reason"] == "unknown tool"
    tool_msgs = [m for m in provider.requests[1].messages if m.role == "tool"]
    assert [m.is_error for m in tool_msgs] == [True, True, True] and all("refused" in m.content for m in tool_msgs)


def test_tool_call_budget_then_forced_answer(registry):
    provider = ScriptedProvider([tool_turn(ASK), answer("Shipped.")])
    res = asyncio.run(_invoke(registry, provider, "Where is A1001?", stack=support_stack(maxToolCalls=1)))
    assert len(res.tool_calls) == 1 and res.answer == "Shipped."
    assert provider.requests[1].tools == ()  # budget spent: the next call offers no tools and must answer


def test_step_limit_stops_a_looping_model(registry):
    provider = ScriptedProvider([tool_turn(ASK)])  # asks for the tool forever
    res = asyncio.run(_invoke(registry, provider, "Where is A1001?", stack=support_stack(maxSteps=3, maxToolCalls=10)))
    assert res.stop_reason == "max_steps" and res.answer == STEP_LIMIT_ANSWER
    assert len(provider.requests) == 3 and provider.requests[-1].tools == ()
    assert len(res.tool_calls) == 2


def test_memory_keeps_only_question_and_answer(registry):
    memory = MemMemory()
    provider = ScriptedProvider([tool_turn(ASK), answer("Shipped.")])
    stack = support_stack()
    asyncio.run(_invoke(registry, provider, "Where is A1001?", stack=stack, memory=memory, session_id="s1"))
    # The Lean design has no memory node unless asked; the plan decides whether memory is used.
    plan = compile_serving(stack, registry)
    if plan.memory:
        assert [m.role for m in memory.saved] == ["user", "assistant"]
    else:
        assert memory.saved == []


def test_without_documents_the_agent_still_uses_tools(registry):
    provider = ScriptedProvider([tool_turn(ASK), answer("Shipped.")])

    async def go() -> Any:
        plan = compile_serving(support_stack(), registry)
        async with McpToolkit("tools", build_server(), plan.toolkits[0].config) as tk:
            return await invoke(
                plan,
                "Where is A1001?",
                principal="alice",
                session_id=None,
                model_provider=provider,
                embed_provider=provider,
                retriever=object(),  # type: ignore[arg-type]  # never queried: no active index yet
                knowledge=MemKnowledge(None, "", {}),
                memory=None,
                toolkits=[tk],
            )

    res = asyncio.run(go())
    assert res.answer == "Shipped." and res.tool_calls[0]["status"] == "ok"
    assert provider.requests[0].messages[-1].content.startswith(rag.NO_SOURCES_NOTE)
    assert rag.TOOLS_ONLY_RULES in provider.requests[0].system  # nothing to cite: no citation instruction


def test_flagged_tool_result_is_replaced_when_the_design_drops(registry):
    """ADR-0044: a tool result with an injection signal reaches the model as a notice, not as data."""
    from iakare_core.planner.wizard import WizardInput, build_stack
    from iakare_runtime.executor import TOOL_RESULT_WITHHELD

    spec, _, _ = build_stack(WizardInput(useCase="support_agent", modelProvider="gemini", dataSensitivity="internal"), "robust")  # type: ignore[arg-type]
    for node in spec.nodes:
        if node.componentRef.startswith("model."):
            node.config["modelId"] = "fake-chat"
        if node.componentRef.startswith("embedding."):
            node.config["modelId"] = "fake-embed"
        if node.componentRef.startswith("toolkit."):
            node.config.update(baseUrl="http://mcp.test/mcp", allowedTools=["get_order_status"])
        if node.componentRef.startswith("security.input"):
            node.config.update(injectionPhrases=['"shipped"'], checkRetrievedContent=True, onRetrievedInjection="drop")
    provider = ScriptedProvider([tool_turn(ASK), answer("I could not read the order status.")])
    res = asyncio.run(_invoke(registry, provider, "Where is order A1001?", stack=spec))
    tool_msg = provider.requests[1].messages[-1]
    assert tool_msg.role == "tool" and tool_msg.content == TOOL_RESULT_WITHHELD
    content = res.guardrails[0]["content"]
    assert content["dropped"] == 1 and content["signals"] == ["design_phrase"]
