"""Model fallback on agent.bounded (ADR-0039): an ordered list of models, moved along on timeout, 429 or 5xx, within the
run's deadline and budget."""

from __future__ import annotations

import asyncio
import copy
from typing import Any

import pytest

from iakare_core import pricing
from iakare_core.ir.models import Edge, Endpoint
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import NotRunnable, Tracer, compile_serving, invoke
from iakare_runtime.providers.base import ChatRequest, Completion
from tests.runtime.fakes import FakeProvider, runnable_stack


class Failing(FakeProvider):
    """TEST-ONLY: fails every call with one error code and counts the calls."""

    def __init__(self, code: ErrorCode, retryable: bool = True, delay_s: float = 0.0) -> None:
        super().__init__()
        self.code, self.retryable, self.delay_s = code, retryable, delay_s

    async def generate(self, request: ChatRequest) -> Completion:
        self.requests.append(request)
        await asyncio.sleep(self.delay_s)
        raise RuntimeFailure(self.code, f"fake: {self.code.value}", retryable=self.retryable)


class Answers(FakeProvider):
    """TEST-ONLY: answers with its own name, so the test can tell which model replied."""

    def __init__(self, text: str) -> None:
        super().__init__(answer=text)


def stack_with_fallbacks(*models: tuple[str, str, str], order: list[str] | None = None, **agent_config: Any) -> Any:
    """`models`: (node id, componentRef, modelId) wired to the agent's fallback port."""
    spec = runnable_stack("chat")
    main = next(n for n in spec.nodes if n.componentRef.startswith("model."))
    agent = next(n for n in spec.nodes if n.componentRef.startswith("agent."))
    for node_id, ref, model_id in models:
        node = copy.deepcopy(main)
        node.id, node.componentRef, node.config = node_id, ref, {**main.config, "modelId": model_id}
        if ref.startswith("model.openai@"):
            node.credentialRefs = {"api": "secret://openai"}
        spec.nodes.append(node)
        spec.edges.append(
            Edge(
                id=f"e-{node_id}",
                source=Endpoint(node=node_id, port="inference"),
                target=Endpoint(node=agent.id, port="fallback"),
                kind="dependency",
            )
        )
    if order is not None:
        agent.config["fallbackOrder"] = order
    agent.config.update(agent_config)
    return spec


def _run(plan: Any, main: Any, fallbacks: list[Any], tracer: Tracer | None = None, on_delta: Any = None) -> Any:
    return asyncio.run(
        invoke(
            plan,
            "hello",
            principal="alice",
            session_id=None,
            model_provider=main,
            embed_provider=None,
            retriever=None,
            knowledge=None,
            memory=None,
            fallback_providers=fallbacks,
            tracer=tracer,
            on_delta=on_delta,
        )
    )


@pytest.mark.parametrize("code", [ErrorCode.timeout, ErrorCode.rate_limited, ErrorCode.unavailable])
def test_a_trigger_moves_to_the_next_model_at_once(registry, code):
    plan = compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup")), registry)
    assert [f.qid for f in plan.fallbacks] == ["backup"]
    assert "backup" not in {n["node"] for n in plan.not_executed}
    main, backup = Failing(code), Answers("from backup")
    tracer = Tracer()
    res = _run(plan, main, [backup], tracer)
    assert res.answer == "from backup" and res.model == "fake-backup"
    assert len(main.requests) == 1  # no retry of the main model when a fallback is there: it hands over at once
    calls = [s for s in tracer.spans if s.name == "model.generate"]
    assert [(s.node, s.status) for s in calls] == [("model", code.value), ("backup", "ok")]
    assert calls[0].attributes["fallbackTo"] == "backup" and calls[1].attributes["fallbackFrom"] == "model"
    assert calls[1].attributes["model"] == "fake-backup" and calls[1].attributes["provider"] == "gemini"


def test_other_failures_and_unlisted_triggers_fail_the_run(registry):
    plan = compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup")), registry)
    backup = Answers("from backup")
    with pytest.raises(RuntimeFailure) as exc:
        _run(plan, Failing(ErrorCode.invalid_input, retryable=False), [backup])
    assert exc.value.code == ErrorCode.invalid_input and backup.requests == []  # a bad request is not the provider's fault

    only_429 = compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup"), fallbackOn=["rate_limited"]), registry)
    with pytest.raises(RuntimeFailure) as exc:
        _run(only_429, Failing(ErrorCode.unavailable, retryable=False), [backup])
    assert exc.value.code == ErrorCode.unavailable and backup.requests == []


def test_models_are_tried_in_fallback_order_and_the_one_that_answers_serves_the_run(registry):
    spec = stack_with_fallbacks(
        ("second", "model.gemini@0.1.0", "fake-second"), ("first", "model.gemini@0.1.0", "fake-first"), order=["first", "second"]
    )
    plan = compile_serving(spec, registry)
    assert [f.qid for f in plan.fallbacks] == ["first", "second"]
    first, second = Failing(ErrorCode.rate_limited), Answers("from second")
    tracer = Tracer()
    res = _run(plan, Failing(ErrorCode.unavailable), [first, second], tracer)
    assert res.answer == "from second" and [s.node for s in tracer.spans if s.name == "model.generate"] == ["model", "first", "second"]


def test_the_last_model_keeps_its_single_retry_and_then_the_run_fails(registry):
    plan = compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup")), registry)
    main, backup = Failing(ErrorCode.unavailable), Failing(ErrorCode.unavailable)
    with pytest.raises(RuntimeFailure) as exc:
        _run(plan, main, [backup])
    assert exc.value.code == ErrorCode.unavailable and len(main.requests) == 1 and len(backup.requests) == 2


def test_no_fallback_without_time_left_before_the_deadline(registry):
    plan = compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup"), deadlineMs=1500), registry)
    backup = Answers("from backup")
    with pytest.raises(RuntimeFailure) as exc:
        _run(plan, Failing(ErrorCode.unavailable, delay_s=0.7), [backup])  # 0.8 s left: under FALLBACK_MIN_S
    assert exc.value.code == ErrorCode.unavailable and backup.requests == []


def test_nothing_streamed_before_a_fallback_and_another_provider_gets_no_raw(registry):
    plan = compile_serving(stack_with_fallbacks(("backup", "model.openai@0.1.0", "gpt-6-luna")), registry)
    plan.agent.config.pop("maxCostUsd", None)
    backup = Answers("from openai")
    sent: list[str] = []

    async def collect(text: str) -> None:
        sent.append(text)

    res = _run(plan, Failing(ErrorCode.timeout), [backup], on_delta=collect)
    assert "".join(sent) == res.answer == "from openai"
    request = backup.requests[0]
    assert request.model == "gpt-6-luna" and all(m.raw is None for m in request.messages)


def test_the_budget_needs_every_model_priced_and_each_call_is_priced_by_its_provider(registry):
    spec = stack_with_fallbacks(("backup", "model.openai@0.1.0", "gpt-6-luna"), maxCostUsd=1.0)
    for n in spec.nodes:
        if n.id == "model":
            n.config["modelId"] = "gemini-3.5-flash-lite"
    plan = compile_serving(spec, registry)
    tracer = Tracer()
    res = _run(plan, Failing(ErrorCode.rate_limited), [Answers("from openai")], tracer)
    assert res.answer == "from openai"
    spans = [{"name": s.name, "status": s.status, "attributes": s.attributes} for s in tracer.spans]
    estimate = pricing.run_cost("gemini", spans)
    assert estimate.usd == pytest.approx(pricing.call_cost("openai", "gpt-6-luna", 10, 5).usd)
    assert "1 failed call(s) reported no tokens" in estimate.note

    unpriced = compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup"), maxCostUsd=1.0), registry)
    with pytest.raises(RuntimeFailure) as exc:
        _run(unpriced, Answers("x"), [Answers("y")])
    assert exc.value.code == ErrorCode.unsupported and "no price" in exc.value.message


def test_compile_needs_an_order_for_two_fallbacks_and_a_model_other_than_the_main_one(registry):
    def reasons(spec: Any) -> str:
        with pytest.raises(NotRunnable) as exc:
            compile_serving(spec, registry)
        return " | ".join(r["reason"] for r in exc.value.reasons)

    two = stack_with_fallbacks(("a", "model.gemini@0.1.0", "fake-a"), ("b", "model.gemini@0.1.0", "fake-b"))
    assert "fallbackOrder must list each model on the fallback port once (a, b)" in reasons(two)
    wrong = stack_with_fallbacks(("a", "model.gemini@0.1.0", "fake-a"), order=["a", "ghost"])
    assert "fallbackOrder must list" in reasons(wrong)
    empty = stack_with_fallbacks(("a", "model.gemini@0.1.0", ""))
    empty.nodes[-1].config.pop("modelId")
    empty.nodes[-1].componentRef = "model.openai-compatible@0.1.0"
    assert "'a': 'modelId' is not set" in reasons(empty) or "'modelId' is not set" in reasons(empty)

    same = runnable_stack("chat")
    agent = next(n for n in same.nodes if n.componentRef.startswith("agent."))
    same.edges.append(
        Edge(
            id="e-self", source=Endpoint(node="model", port="inference"), target=Endpoint(node=agent.id, port="fallback"), kind="dependency"
        )
    )
    assert "is the agent's model and its fallback" in reasons(same)


def test_without_fallbacks_nothing_changes(registry):
    plan = compile_serving(runnable_stack("chat"), registry)
    assert plan.fallbacks == ()
    main = Failing(ErrorCode.unavailable)
    with pytest.raises(RuntimeFailure):
        _run(plan, main, [])
    assert len(main.requests) == 2  # the existing single retry (ADR-0026 era behaviour)
    with pytest.raises(RuntimeFailure) as exc:
        _run(compile_serving(stack_with_fallbacks(("backup", "model.gemini@0.1.0", "fake-backup")), registry), FakeProvider(), [])
    assert exc.value.code == ErrorCode.unavailable and "fallback models" in exc.value.message


def test_a_switch_mid_run_drops_the_first_providers_raw_turns(registry):
    """Step 1 (main, gemini) asks for a tool and carries `raw`; step 2 fails over to an OpenAI model, which must not
    receive Gemini's representation of that turn (ChatMessage.raw never crosses providers)."""
    import dataclasses

    from iakare_runtime.executor import PlanNode
    from tests.runtime.test_agent_actions import LIST, World, tool_turn

    world = World(registry)
    backup = PlanNode("backup", "model.openai", {"modelId": "gpt-6-luna"}, {})
    world.plan = dataclasses.replace(world.plan, fallbacks=(backup,))

    class ToolThenDown(FakeProvider):
        async def generate(self, request: ChatRequest) -> Completion:
            self.requests.append(request)
            if len(self.requests) == 1:
                return dataclasses.replace(tool_turn(LIST), raw={"gemini": "signature"})
            raise RuntimeFailure(ErrorCode.unavailable, "fake: 503", retryable=True)

    main, openai = ToolThenDown(), Answers("Manicure e pedicure.")
    res = world.run(main, "quais serviços?", fallback_providers=[openai])  # type: ignore[arg-type]
    assert res.answer == "Manicure e pedicure." and res.model == "gpt-6-luna"
    assistant = [m for m in openai.requests[0].messages if m.role == "assistant"]
    assert assistant and assistant[0].tool_calls and all(m.raw is None for m in openai.requests[0].messages)


def test_the_deploy_plan_probes_every_fallback_model(registry):
    from iakare_api.runtime.deploy import dependencies

    plan = compile_serving(stack_with_fallbacks(("backup", "model.openai@0.1.0", "gpt-6-luna")), registry)
    models = [(d.node, d.detail["provider"], d.detail["modelId"]) for d in dependencies(plan) if d.kind == "model"]
    assert models == [("model", "gemini", "fake-chat"), ("backup", "openai", "gpt-6-luna")]
