"""Call a judge model for one metric (ADR-0021). Content goes to the provider and is never logged or returned."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from iakare_core.evaluation import judge
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.planner import planner_temperature
from iakare_runtime.providers.base import ChatMessage, ChatRequest, Provider

JUDGE_TIMEOUT_S = 30.0
JUDGE_MAX_OUTPUT_TOKENS = 2048
RETRY_DELAY_S = 1.5


@dataclass(frozen=True)
class Judged:
    outcome: judge.Outcome
    calls: int  # judge requests actually sent (0 when skipped before calling)
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float = 0.0


async def score(
    provider: Provider,
    kind: str,
    model: str,
    metric: str,
    data: judge.JudgeInput,
    *,
    timeout_s: float = JUDGE_TIMEOUT_S,
    retry_delay_s: float = RETRY_DELAY_S,
) -> Judged:
    """One judged metric. A transient failure is retried once; anything else is a `failed` outcome with its code,
    never an exception and never a guessed score."""
    skip = judge.precheck(metric, data)
    if skip is not None:
        return Judged(skip, 0)
    system, user = judge.request(metric, data)
    temperature, _ = planner_temperature(kind, model)
    req = ChatRequest(
        model=model,
        system=system,
        messages=[ChatMessage("user", user)],
        max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS,
        temperature=temperature,
        timeout_s=timeout_s,
        json_output=True,
    )
    started = time.perf_counter()
    calls = 0
    for attempt in range(2):
        calls += 1
        try:
            completion = await provider.generate(req)
        except RuntimeFailure as exc:
            if exc.retryable and attempt == 0:
                await asyncio.sleep(retry_delay_s)
                continue
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            return Judged(judge.Outcome(metric, "failed", reason=exc.code.value), calls, latency_ms=elapsed)
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        return Judged(judge.parse(metric, completion.text), calls, completion.input_tokens, completion.output_tokens, elapsed)
    raise AssertionError("unreachable")  # pragma: no cover
