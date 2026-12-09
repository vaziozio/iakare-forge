"""Run the wizard's planner model (ADR-0014, ADR-0016): several samples voted item by item, at most one repair per
sample, rule-based fallback; an in-memory cache, single-flight and limits keep repeated clicks from costing again.

The provider gets the description and the fixed system prompt only: no tools, no documents, no secrets. Its replies
are validated by `iakare_core.planner.assist.parse_proposal` and merged by `iakare_core.planner.consensus`; nothing
they say is executed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from iakare_core.planner import assist, consensus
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
    samples_requested: int = 1
    samples_valid: int = 0
    sample_failures: list[str] = field(default_factory=list)  # one reason per failed sample (no reply text)
    retries: int = 0  # transient provider failures retried (once per sample at most)
    consensus: consensus.Consensus | None = None


def _add(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else a + b


def planner_temperature(kind: str, model: str) -> tuple[float | None, str]:
    """Temperature 0 where the provider honours it; otherwise left unset, with the reason. Consensus (not the
    temperature) is what makes the result stable, because not every provider lets the caller lower it."""
    if kind == "anthropic":
        return None, "not sent: the Anthropic API version in use removed temperature"
    if kind == "openai":
        return None, "not sent: some OpenAI models accept only their default temperature (not verified per model here)"
    if kind == "gemini":
        m = re.match(r"gemini-(\d+)(?:\.(\d+))?", model)
        if m and (int(m[1]), int(m[2] or 0)) >= (3, 6):
            return None, "not sent: Gemini 3.6+ and Gemini 4 ignore custom temperature (Gemini API docs, 2026-12-08)"
    return 0.0, "temperature 0"


@dataclass
class _Sample:
    proposal: assist.Proposal | None = None
    errors: list[str] = field(default_factory=list)
    repairs: int = 0
    failure: str | None = None
    retried: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None


async def _sample(
    provider: Provider, model: str, system: str, description: str, timeout_s: float, temperature: float | None, retry_delay_s: float
) -> _Sample:
    out = _Sample()
    messages = [ChatMessage("user", assist.user_prompt(description))]
    attempt = 0
    while attempt < 2:
        try:
            completion = await provider.generate(
                ChatRequest(
                    model=model,
                    system=system,
                    messages=list(messages),
                    max_output_tokens=6144,
                    temperature=temperature,
                    timeout_s=timeout_s,
                    json_output=True,
                )
            )
        except RuntimeFailure as exc:
            if exc.retryable and not out.retried:  # 503/429/timeout: no reply, so nothing was charged; one retry
                out.retried = True
                await asyncio.sleep(retry_delay_s)
                continue
            out.failure = f"planner unavailable ({exc.code.value}): {exc.message}"
            return out
        out.input_tokens = _add(out.input_tokens, completion.input_tokens)
        out.output_tokens = _add(out.output_tokens, completion.output_tokens)
        proposal, errors = assist.parse_proposal(completion.text)
        out.repairs = attempt
        if proposal is not None:
            out.proposal, out.errors = proposal, []
            return out
        out.errors = errors
        if attempt == 0:
            messages += [ChatMessage("assistant", completion.text), ChatMessage("user", assist.repair_prompt(errors))]
        attempt += 1
    out.failure = "planner reply was still invalid after one repair"
    return out


async def interpret(
    provider: Provider | None,
    model: str | None,
    description: str,
    *,
    registry: Registry | None = None,
    timeout_s: float = 45.0,
    samples: int = 1,
    temperature: float | None = None,
    retry_delay_s: float = 1.5,
) -> PlannerRun:
    """provider None: rules only (no model configured). Samples run concurrently; failed or invalid samples drop out
    of the vote, and with none left the keyword rules answer, with the reason stated. The description is never
    logged."""
    t0 = time.perf_counter()
    rules = assist.interpret_rules(description)
    if provider is None or not model:
        return PlannerRun(rules, "rules", None, fallback_reason="no planner model selected", samples_requested=0)
    system = assist.system_prompt(registry)
    results = await asyncio.gather(
        *(_sample(provider, model, system, description, timeout_s, temperature, retry_delay_s) for _ in range(samples))
    )
    run = PlannerRun(rules, "rules", model, samples_requested=samples)
    for r in results:
        run.input_tokens = _add(run.input_tokens, r.input_tokens)
        run.output_tokens = _add(run.output_tokens, r.output_tokens)
        run.repairs += r.repairs
        run.retries += r.retried
        if r.failure:
            run.sample_failures.append(r.failure)
    valid = [r.proposal for r in results if r.proposal is not None]
    run.samples_valid = len(valid)
    if valid:
        run.proposal, run.consensus = consensus.merge(valid, rules, requested=samples)
        run.source = "llm"
    else:
        run.fallback_reason = run.sample_failures[0] if run.sample_failures else "no valid planner reply"
        run.errors = next((r.errors for r in reversed(results) if r.errors), [])
    run.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    log.info(
        "wizard planner source=%s model=%s samples=%d valid=%d repairs=%d",
        run.source,
        model,
        samples,
        run.samples_valid,
        run.repairs,
    )
    return run


# ---------------------------------------------------------------- cache, single-flight and limits (ADR-0016)


def cache_key(*parts: object) -> str:
    """SHA-256 over everything that determines the planner's input; the description itself is never kept."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class PlannerGate:
    """Per-installation, in-memory only (nothing written to disk; lost on restart):
    - cache: a successful interpretation is reused for the same input for `ttl_s` (bounded entries, LRU);
    - single-flight: identical requests in progress share one planner call;
    - limits: interpretations per minute and provider-reported tokens per UTC day. Over a limit, no call is made."""

    def __init__(
        self,
        *,
        ttl_s: float = 86_400,
        max_entries: int = 256,
        calls_per_minute: int = 10,
        daily_tokens: int = 300_000,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        self.ttl_s, self.max_entries = ttl_s, max_entries
        self.calls_per_minute, self.daily_tokens = calls_per_minute, daily_tokens
        self._clock, self._today = clock, today
        self._cache: OrderedDict[str, tuple[float, PlannerRun]] = OrderedDict()
        self._inflight: dict[str, asyncio.Future[PlannerRun]] = {}
        self._calls: deque[float] = deque()
        self._day: date = today()
        self._tokens = 0

    def usage(self) -> dict[str, int]:
        self._roll()
        return {"callsLastMinute": len(self._calls), "tokensToday": self._tokens}

    def _roll(self) -> None:
        now, day = self._clock(), self._today()
        while self._calls and now - self._calls[0] >= 60:
            self._calls.popleft()
        if day != self._day:
            self._day, self._tokens = day, 0

    def cached(self, key: str) -> PlannerRun | None:
        hit = self._cache.get(key)
        if hit is None:
            return None
        stored, run = hit
        if self._clock() - stored >= self.ttl_s:
            del self._cache[key]
            return None
        self._cache.move_to_end(key)
        return run

    def refusal(self) -> str | None:
        """Why a new planner call is not allowed now, or None."""
        self._roll()
        if self.calls_per_minute and len(self._calls) >= self.calls_per_minute:
            return f"planner limit reached: {self.calls_per_minute} interpretations per minute on this installation"
        if self.daily_tokens and self._tokens >= self.daily_tokens:
            return f"planner limit reached: {self.daily_tokens} provider-reported tokens today (UTC) on this installation"
        return None

    def record(self, input_tokens: int | None, output_tokens: int | None) -> None:
        """Count an uncached planner call made outside `run` (the golden set, ADR-0030) against the same limits."""
        self._roll()
        self._calls.append(self._clock())
        self._tokens += (input_tokens or 0) + (output_tokens or 0)

    async def run(self, key: str, call: Callable[[], Awaitable[PlannerRun]], *, refresh: bool = False) -> tuple[PlannerRun, str]:
        """(run, how): how is "cache", "shared" (joined an identical call in progress) or "call"."""
        if not refresh and (hit := self.cached(key)) is not None:
            return hit, "cache"
        if (pending := self._inflight.get(key)) is not None:
            return await asyncio.shield(pending), "shared"
        future: asyncio.Future[PlannerRun] = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        self._calls.append(self._clock())
        try:
            run = await call()
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()  # retrieved: no "never retrieved" warning when nobody joined
            raise
        finally:
            self._inflight.pop(key, None)
        future.set_result(run)
        self._tokens += (run.input_tokens or 0) + (run.output_tokens or 0)
        if run.source == "llm":  # fallbacks are not cached: the next click may reach the planner
            self._cache[key] = (self._clock(), run)
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)
        return run, "call"
