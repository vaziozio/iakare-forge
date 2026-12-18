"""Agent with actions (ADR-0017, BACKLOG M3-14/15/16/17/18) against the example booking server, in process.
Model replies are TEST-ONLY scripts: they decide nothing, the tests check what the platform lets through.
Fixed clock: Tuesday 2026-12-08 12:00 UTC = 09:00 in America/Sao_Paulo."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from iakare_booking_demo.server import build_server
from iakare_runtime import messages
from iakare_runtime.actions import Decision, InMemoryActions, reply_decision
from iakare_runtime.executor import compile_serving, invoke
from iakare_runtime.factory import embedding_fingerprint
from iakare_runtime.providers.base import Completion, ToolCall
from iakare_runtime.tools.mcp_toolkit import McpToolkit
from tests.runtime.fakes import ScriptedProvider, support_stack
from tests.runtime.test_executor import MemKnowledge, _indexed

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
SESSION = "s-booking-test-0001"
VALUES = {"customer_phone": "+55 11 90000-0001", "customer_name": "Test Customer"}
LIST = ToolCall("c0", "list_services", {})
BOOK = ToolCall("c1", "book", {"service_id": "manicure", "staff_id": "ana", "start": "2026-12-09T10:00"})
INSTRUCTIONS = "You book appointments for Example Nail Studio. Always speak Portuguese."


def tool_turn(*calls: ToolCall) -> Completion:
    return Completion("", "fake-chat", 10, 4, tool_calls=calls)


def answer(text: str) -> Completion:
    return Completion(text, "fake-chat", 12, 6)


def booking_stack(**toolkit: Any) -> Any:
    spec = support_stack(
        allowed=("list_services", "find_slots", "my_bookings", "book", "cancel"),
        instructions=INSTRUCTIONS,
        timezone="America/Sao_Paulo",
    )
    for node in spec.nodes:
        if node.componentRef.startswith("toolkit."):
            node.config.update(
                {
                    "confirmTools": ["book", "cancel"],
                    "boundArguments": {
                        "customer_phone": "session.customer_phone",
                        "customer_name": "session.customer_name",
                        "idempotency_key": "action.id",
                    },
                }
                | toolkit
            )
    return spec


class World:
    """One booking server and one action store shared by the turns of a conversation."""

    def __init__(self, registry: Any, stack: Any = None) -> None:
        self.registry = registry
        self.server = build_server(clock=lambda: NOW)
        self.actions = InMemoryActions()
        self.plan = compile_serving(stack or booking_stack(), registry)

    async def turn(self, provider: ScriptedProvider, question: str, *, now: datetime = NOW, **kw: Any) -> Any:
        index, data = await _indexed()
        knowledge = MemKnowledge("alias", embedding_fingerprint(self.plan.embedder.config), data)
        async with McpToolkit("tools", self.server, self.plan.toolkits[0].config) as tk:
            return await invoke(
                self.plan,
                question,
                principal="alice",
                session_id=kw.pop("session_id", SESSION),
                model_provider=provider,
                embed_provider=provider,
                retriever=index,
                knowledge=knowledge,
                memory=None,
                toolkits=[tk],
                clock=lambda: now,
                actions=self.actions,
                session_values=kw.pop("session_values", VALUES),
                **kw,
            )

    def run(self, provider: ScriptedProvider, question: str, **kw: Any) -> Any:
        return asyncio.run(self.turn(provider, question, **kw))

    def bookings(self) -> list[dict[str, Any]]:
        async def go() -> Any:
            async with McpToolkit("check", self.server, {"allowedTools": ["my_bookings"]}) as tk:
                await tk.tools()
                out = await tk.call(ToolCall("x", "my_bookings", {"customer_phone": VALUES["customer_phone"]}))
                return out.content

        import json

        return list(json.loads(asyncio.run(go()))["bookings"])


def test_instructions_time_and_bound_arguments_reach_the_model_correctly(registry):
    world = World(registry)
    provider = ScriptedProvider([answer("Olá! Qual serviço você quer?")])
    res = world.run(provider, "Oi, quero marcar unha")
    system = provider.requests[0].system
    assert system.startswith("Instructions from the application owner:\n" + INSTRUCTIONS)
    assert system.index("Platform rules") > system.index(INSTRUCTIONS)  # the platform's rules come last and win
    assert "Tuesday 2026-12-08 09:00 (America/Sao_Paulo, UTC-03:00)" in system
    assert res.instructions_hash and res.instructions_hash.startswith("sha256:")
    assert all(s.attributes.get("instructionsHash") == res.instructions_hash for s in res.spans if s.name == "model.generate")
    tools = {t.name: t for t in provider.requests[0].tools}
    assert set(tools["book"].parameters["properties"]) == {"service_id", "staff_id", "start"}  # bound ones hidden
    assert "customer_phone" not in tools["my_bookings"].parameters.get("required", [])
    assert "only after the user confirms" in tools["book"].description
    assert "+55" not in str([r.messages for r in provider.requests])  # the phone never goes to the model


def test_a_write_is_only_proposed_then_runs_once_after_yes(registry):
    world = World(registry)
    propose = ScriptedProvider([tool_turn(BOOK), answer("Manicure com a Ana amanhã às 10h. Confirma?")])
    first = world.run(propose, "Pode ser amanhã às 10h com a Ana")
    assert first.tool_calls[0]["status"] == "pending" and world.bookings() == []  # nothing written yet
    pending = first.pending_action
    assert pending["tool"] == "book" and pending["arguments"] == BOOK.arguments
    assert "customer_phone" not in pending["arguments"]
    assert len(propose.requests) == 2 and propose.requests[1].tools == ()  # after proposing, the model only answers
    assert "Not executed" in propose.requests[1].messages[-1].content
    assert [s.name for s in first.spans].count("action.propose") == 1

    confirm = ScriptedProvider([answer("Pronto, agendado!")])
    second = world.run(confirm, "Sim!")
    assert second.action == {"id": pending["id"], "tool": "book", "decision": "confirmed", "status": "executed", "reason": None}
    assert second.tool_calls[0]["confirmed"] is True and second.pending_action is None
    assert "executed" in confirm.requests[0].messages[-1].content and "Platform note" in confirm.requests[0].messages[-1].content
    booked = world.bookings()
    assert len(booked) == 1 and booked[0]["start"] == "2026-12-09T10:00" and booked[0]["customer_name"] == "Test Customer"

    replay = world.run(ScriptedProvider([answer("ok")]), "sim", decision=Decision(True, pending["id"]))
    assert replay.action["status"] == "refused" and "already handled" in replay.action["reason"]
    assert len(world.bookings()) == 1  # a repeated confirmation never books twice


def test_no_and_other_replies_do_not_run_anything(registry):
    world = World(registry)
    world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h com a Ana")
    unclear = world.run(ScriptedProvider([answer("Quer outro horário?")]), "sim, mas às 11h")
    assert unclear.action is None and unclear.pending_action is not None  # not an exact yes: still pending
    declined = world.run(ScriptedProvider([answer("Tudo bem, não marquei.")]), "Não")
    assert declined.action["status"] == "rejected" and declined.pending_action is None
    assert world.bookings() == []


def test_expired_other_session_and_changed_arguments_are_refused(registry):
    world = World(registry)
    first = world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h")
    action_id = first.pending_action["id"]
    other = world.run(ScriptedProvider([answer("?")]), "sim", session_id="s-other-session-0002", decision=Decision(True, action_id))
    assert other.action["status"] == "refused" and "no such action" in other.action["reason"]
    late = world.run(ScriptedProvider([answer("?")]), "sim", now=NOW + timedelta(minutes=11))
    assert late.action is None  # an exact yes with nothing pending (it expired) decides nothing
    explicit = world.run(ScriptedProvider([answer("?")]), "sim", now=NOW + timedelta(minutes=11), decision=Decision(True, action_id))
    assert explicit.action["status"] == "refused" and "expired" in explicit.action["reason"]

    world2 = World(registry)
    second = world2.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h")
    stored = world2.actions.items[second.pending_action["id"]]
    tampered = type(stored)(**{**stored.__dict__, "arguments": {**stored.arguments, "start": "2026-12-09T11:00"}})
    world2.actions.items[stored.id] = tampered
    res = world2.run(ScriptedProvider([answer("?")]), "sim")
    assert res.action["status"] == "failed" and "does not match its hash" in res.action["reason"]
    assert world2.bookings() == []


def test_writes_need_a_session_values_and_confirm_tools(registry):
    world = World(registry)
    no_session = world.run(ScriptedProvider([tool_turn(BOOK), answer("?")]), "amanhã 10h", session_id=None)
    assert no_session.tool_calls[0]["status"] == "blocked" and "session" in no_session.tool_calls[0]["reason"]
    no_phone = world.run(ScriptedProvider([tool_turn(BOOK), answer("?")]), "amanhã 10h", session_values={"customer_name": "X"})
    assert no_phone.tool_calls[0]["status"] == "blocked" and "session has no value" in no_phone.tool_calls[0]["reason"]
    bad = world.run(ScriptedProvider([tool_turn(ToolCall("c2", "book", {"service_id": "manicure"})), answer("?")]), "x")
    assert bad.tool_calls[0]["status"] == "blocked" and "schema" in bad.tool_calls[0]["reason"]  # checked before proposing

    plain = World(registry, booking_stack(confirmTools=[]))
    res = plain.run(ScriptedProvider([tool_turn(BOOK), answer("?")]), "amanhã 10h")
    assert res.tool_calls[0]["status"] == "blocked" and "confirmTools" in res.tool_calls[0]["reason"]
    assert res.pending_action is None and plain.bookings() == []


def test_read_tools_get_bound_values_and_one_action_at_a_time(registry):
    world = World(registry)
    mine = world.run(ScriptedProvider([tool_turn(ToolCall("m", "my_bookings", {})), answer("Você não tem horários.")]), "meus horários?")
    assert mine.tool_calls[0]["status"] == "ok"
    two = ToolCall("c3", "book", {"service_id": "pedicure", "staff_id": "bia", "start": "2026-12-09T10:00"})
    res = world.run(ScriptedProvider([tool_turn(BOOK, two), answer("Confirma?")]), "dois horários")
    assert [t["status"] for t in res.tool_calls] == ["pending", "blocked"]
    assert "one action at a time" in res.tool_calls[1]["reason"]


def test_compile_reports_prompt_refs_and_time_zones(registry):
    import pytest

    from iakare_runtime.executor import NotRunnable

    for agent, expected in (({"systemPromptRef": "prompts/x"}, "systemPromptRef"), ({"timezone": "Mars/Base"}, "unknown time zone")):
        with pytest.raises(NotRunnable) as err:
            compile_serving(support_stack(**agent), registry)
        assert expected in str(err.value)


def test_reply_decision_is_exact():
    assert reply_decision("Sim!") is True and reply_decision("  pode SIM ") is True and reply_decision("yes.") is True
    assert reply_decision("Não") is False and reply_decision("nao quero") is False
    assert reply_decision("sim, mas às 11h") is None and reply_decision("simples") is None and reply_decision("") is None


class FlakyProvider(ScriptedProvider):
    """TEST-ONLY: fails the first `fail` calls with a retryable 503, then follows the script."""

    def __init__(self, script: list[Completion], fail: int, code: Any = None) -> None:
        super().__init__(script)
        self.fail = fail
        self.calls = 0
        self.code = code

    async def generate(self, request: Any) -> Completion:
        from iakare_core.plugins.contracts import ErrorCode
        from iakare_runtime.errors import RuntimeFailure

        self.calls += 1
        if self.calls <= self.fail:
            raise RuntimeFailure(
                self.code or ErrorCode.unavailable,
                "fake: provider unavailable (503)",
                provider_status=503,
                provider_code="UNAVAILABLE",
                provider_message="The model is overloaded.",
            )
        return await super().generate(request)


def test_a_retryable_model_failure_is_retried_once(registry, monkeypatch):
    import pytest

    from iakare_core.plugins.contracts import ErrorCode
    from iakare_runtime import executor
    from iakare_runtime.errors import RuntimeFailure

    monkeypatch.setattr(executor, "MODEL_RETRY_DELAY_S", 0.0)
    world = World(registry)
    ok = world.run(FlakyProvider([answer("Qual serviço?")], fail=1), "oi")
    assert ok.answer == "Qual serviço?"
    model_span = next(s for s in ok.spans if s.name == "model.generate")
    assert model_span.attributes["retried"] == "unavailable" and model_span.attributes["attempts"] == 2
    assert model_span.attributes["firstFailure"] == {
        "errorCode": "unavailable",
        "providerStatus": 503,
        "providerCode": "UNAVAILABLE",
        "providerMessage": "The model is overloaded.",
    }
    assert model_span.status == "ok"
    with pytest.raises(RuntimeFailure):
        world.run(FlakyProvider([answer("x")], fail=2), "oi")  # only one retry
    with pytest.raises(RuntimeFailure):
        world.run(FlakyProvider([answer("x")], fail=1, code=ErrorCode.invalid_input), "oi")  # not retryable


def test_a_decision_that_was_not_applied_gets_a_fixed_reply_without_a_model_call(registry):
    """ADR-0024: a repeated confirmation used to reach the model, which answered "not in the documents"."""
    world = World(registry)
    world.plan.agent.config["language"] = "pt-BR"
    first = world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h com a Ana")
    action_id = first.pending_action["id"]
    world.run(ScriptedProvider([answer("Pronto, agendado!")]), "sim")

    model = ScriptedProvider([answer(messages.text("no_evidence"))])
    replay = world.run(model, "Confirmar", decision=Decision(True, action_id))
    assert replay.stop_reason == "action_refused" and replay.answer == messages.text("action_handled", "pt-BR")
    assert replay.action["status"] == "refused" and model.requests == []  # the model was never asked
    assert len(world.bookings()) == 1

    other = world.run(model, "sim", session_id="s-other-session-0002", decision=Decision(True, action_id))
    assert other.answer == messages.text("action_none", "pt-BR") and model.requests == []
    world2 = World(registry)
    late_id = world2.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h").pending_action["id"]
    late = world2.run(model, "sim", now=NOW + timedelta(minutes=11), decision=Decision(True, late_id))
    assert late.answer == messages.text("action_expired") and late.stop_reason == "action_refused"  # default: English


def test_the_agent_language_sets_the_prompt_and_the_platform_replies(registry):
    world = World(registry)
    world.plan.agent.config["language"] = "pt-BR"
    provider = ScriptedProvider([answer(messages.text("no_evidence", "pt-BR"))])
    res = world.run(provider, "Vocês fazem tatuagem?")
    system = provider.requests[0].system
    assert "Reply in Brazilian Portuguese" in system and messages.text("no_evidence", "pt-BR") in system
    assert messages.text("no_evidence") not in system
    assert res.stop_reason == "no_evidence" and res.no_evidence  # recognised in the agent's language

    english = World(registry)
    plain = ScriptedProvider([answer(messages.text("no_evidence"))])
    out = english.run(plain, "Do you do tattoos?")
    assert "Reply in" not in plain.requests[0].system and out.stop_reason == "no_evidence"


def test_an_answer_about_a_declined_action_passes_the_output_check(registry):
    """Live finding: "não" to a proposal was withheld (no citation, no tool call), though the decline is a fact."""
    from dataclasses import replace

    from iakare_runtime.executor import PlanNode

    world = World(registry)
    guard = PlanNode("out", "security.output", {"requireCitations": True}, {})
    world.plan = replace(world.plan, output_guard=guard)
    world.run(ScriptedProvider([tool_turn(BOOK), answer("Manicure amanhã às 10h. Confirma?")]), "amanhã 10h com a Ana")
    declined = world.run(ScriptedProvider([answer("Tudo bem, não marquei o horário.")]), "não")
    assert declined.action["status"] == "rejected"
    assert declined.stop_reason == "answered" and declined.answer == "Tudo bem, não marquei o horário."
    unsupported = world.run(ScriptedProvider([answer("A manicure custa R$ 50.")]), "Quanto custa?")
    assert unsupported.stop_reason == "withheld"  # without a decision or a source, a claim is still withheld


def test_a_declined_action_is_not_proposed_again_in_the_same_turn(registry):
    """Live finding: after "não", the model proposed the same booking again in that turn."""
    world = World(registry)
    world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h com a Ana")
    again = ScriptedProvider([tool_turn(BOOK), answer("Tudo bem. Quer outro horário?")])
    res = world.run(again, "não")
    assert res.action["status"] == "rejected" and res.pending_action is None
    assert "book" not in {t.name for t in again.requests[0].tools}  # not offered after a no
    assert res.tool_calls[0]["status"] == "blocked" and "just declined" in res.tool_calls[0]["reason"]
    assert world.bookings() == []
    later = world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "então amanhã 10h mesmo")
    assert later.pending_action is not None  # the next turn can propose again


@pytest.mark.parametrize("text", ["Não, cancelar.", "não cancela", "No, cancel it.", "Não, obrigada", "No, thanks", "Não confirmo."])
def test_a_no_that_says_cancel_declines_the_proposal(registry, text):
    """Live finding: "Não, cancelar." was read as a request to cancel something already booked."""
    world = World(registry)
    world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h com a Ana")
    provider = ScriptedProvider([answer("Tudo bem, não marquei.")])
    res = world.run(provider, text)
    assert res.action["status"] == "rejected" and res.pending_action is None
    said = provider.requests[0].messages[-1].content
    assert "refers to that proposal" in said and "not to anything that already exists" in said
    assert world.bookings() == []


@pytest.mark.parametrize("text", ["não, prefiro às 15h", "não, cancelar a de ontem", "cancelar meu horário de sexta"])
def test_a_reply_that_asks_for_more_is_not_a_bare_no(text):
    assert reply_decision(text) is None


def test_after_decline_allow_new_proposal_lets_the_agent_offer_another_write(registry):
    """afterDecline=allowNewProposal (IR): a "no" may end in another proposal in the same turn, still confirmed."""
    world = World(registry)
    world.plan.agent.config["afterDecline"] = "allowNewProposal"
    world.run(ScriptedProvider([tool_turn(BOOK), answer("Confirma?")]), "amanhã 10h com a Ana")
    again = ScriptedProvider([tool_turn(BOOK), answer("Tudo bem. Posso marcar esse outro horário?")])
    res = world.run(again, "não")
    assert res.action["status"] == "rejected"
    assert "book" in {t.name for t in again.requests[0].tools}
    assert res.pending_action is not None  # a new proposal, waiting for the user
    assert world.bookings() == []  # nothing ran without a confirmation


def test_max_cost_usd_stops_the_loop_after_the_call_that_reaches_it(registry):
    """ADR-0026: checked after each model call from the price table; the crossing call is paid, no further call runs."""
    world = World(registry)
    assert world.plan.model.component.startswith("model.gemini")
    world.plan.model.config["modelId"] = "gemini-3.5-flash-lite"  # priced: a tool turn of 10 in / 4 out is 1.3e-05 USD
    world.plan.agent.config["maxCostUsd"] = 0.00001
    provider = ScriptedProvider([tool_turn(LIST), answer("never reached")])
    res = world.run(provider, "quais serviços?")
    assert res.stop_reason == "cost_limit" and res.answer == messages.text("cost_limit")
    assert len(provider.requests) == 1 and res.tool_calls == []  # no tool ran, no second call
    world.plan.agent.config["maxCostUsd"] = 1.0
    ok = world.run(ScriptedProvider([tool_turn(LIST), answer("Manicure e pedicure.")]), "quais serviços?")
    assert ok.stop_reason == "answered"


def test_max_cost_usd_on_an_unpriced_model_refuses_the_run(registry):
    from iakare_core.plugins.contracts import ErrorCode
    from iakare_runtime.errors import RuntimeFailure

    world = World(registry)
    world.plan.agent.config["maxCostUsd"] = 1.0  # fake-chat has no price: the limit cannot be checked
    provider = ScriptedProvider([answer("never")])
    with pytest.raises(RuntimeFailure) as exc:
        world.run(provider, "oi")
    assert exc.value.code == ErrorCode.unsupported and "no price" in exc.value.message and provider.requests == []
