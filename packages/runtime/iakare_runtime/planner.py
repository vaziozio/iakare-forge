"""Run the wizard's planner model (ADR-0014): one call, at most one repair, rule-based fallback.

The provider gets the description and the fixed system prompt only: no tools, no documents, no secrets. Its reply is
validated by `iakare_core.planner.assist.parse_proposal`; nothing it says is executed.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from iakare_core.planner import assist
from iakare_core.registry.loader import Registry
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Provider

log = logging.getLogger(__name__)


@dataclass
class PlannerRun:
    proposal: assist.Proposal
    source: str  # "llm" | "rules"
    model: str | None
    repairs: int = 0
    fallback_reason: str | None = None
    errors: list[str] = field(default_factory=list)  # validation problems of the last invalid reply (no reply text)
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float = 0.0


def _add(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else a + b


async def interpret(
    provider: Provider | None, model: str | None, description: str, *, registry: Registry | None = None, timeout_s: float = 45.0
) -> PlannerRun:
    """provider None: rules only (no model configured). Provider failures and invalid replies fall back to rules,
    with the reason stated; the description is never logged."""
    t0 = time.perf_counter()
    if provider is None or not model:
        return PlannerRun(assist.interpret_rules(description), "rules", None, fallback_reason="no planner model selected")
    messages = [ChatMessage("user", assist.user_prompt(description))]
    system = assist.system_prompt(registry)
    run = PlannerRun(assist.interpret_rules(description), "rules", model)
    for attempt in range(2):
        try:
            completion = await provider.generate(
                ChatRequest(
                    model=model,
                    system=system,
                    messages=list(messages),
                    max_output_tokens=6144,
                    timeout_s=timeout_s,
                    json_output=True,
                )
            )
        except RuntimeFailure as exc:
            run.fallback_reason = f"planner unavailable ({exc.code.value}): {exc.message}"
            break
        run.input_tokens = _add(run.input_tokens, completion.input_tokens)
        run.output_tokens = _add(run.output_tokens, completion.output_tokens)
        proposal, errors = assist.parse_proposal(completion.text)
        if proposal is not None:
            run.proposal, run.source, run.errors, run.repairs = proposal, "llm", [], attempt
            run.fallback_reason = None
            break
        run.errors = errors
        run.repairs = attempt
        if attempt == 0:
            messages += [ChatMessage("assistant", completion.text), ChatMessage("user", assist.repair_prompt(errors))]
        else:
            run.fallback_reason = "planner reply was still invalid after one repair"
    run.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    log.info("wizard planner source=%s model=%s repairs=%d fallback=%s", run.source, model, run.repairs, bool(run.fallback_reason))
    return run
