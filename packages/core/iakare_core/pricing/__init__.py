"""Estimated cost from a dated price table (ADR-0022).

Prices come from the providers' own pages, entered by hand with the source URL and the date they were read. Nothing
fetches prices at run time. An estimate is the provider-reported tokens times the prices valid on the call's date; a
model that is not in the table, or a call without reported tokens, has no estimate, and the reason says why.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import cache
from importlib import resources
from typing import Any

PER = 1_000_000  # prices are per 1M tokens
NOT_INCLUDED = ("embeddings", "tool servers", "vector store", "storage", "compute", "egress")


@dataclass(frozen=True)
class Tier:
    input: float
    output: float
    cached_input: float | None = None


@dataclass(frozen=True)
class Price:
    provider: str
    model: str
    kind: str  # chat | embedding
    base: Tier
    long_above: int | None  # input tokens above which the long-context tier applies
    long: Tier | None
    valid_from: date | None
    valid_until: date | None
    source: str
    verified_on: str

    def tier(self, input_tokens: int) -> Tier:
        if self.long is not None and self.long_above is not None and input_tokens > self.long_above:
            return self.long
        return self.base


@dataclass(frozen=True)
class Table:
    version: str
    currency: str
    prices: tuple[Price, ...]

    def find(self, provider: str, model: str, on: date) -> Price | None:
        name = normalize(model)
        for p in self.prices:
            if p.provider != provider or p.model != name:
                continue
            if p.valid_from is not None and on < p.valid_from:
                continue
            if p.valid_until is not None and on > p.valid_until:
                continue
            return p
        return None


def normalize(model: str) -> str:
    """Model ids as the table writes them: Gemini's 'models/' prefix removed."""
    name = (model or "").strip()
    return name.removeprefix("models/")


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _tier(raw: dict[str, Any]) -> Tier:
    return Tier(float(raw["input"]), float(raw.get("output") or 0.0), raw.get("cachedInput"))


def parse(raw: dict[str, Any]) -> Table:
    prices = []
    for e in raw["prices"]:
        long = e.get("longContext")
        prices.append(
            Price(
                provider=e["provider"],
                model=e["model"],
                kind=e.get("kind", "chat"),
                base=_tier(e),
                long_above=int(long["aboveInputTokens"]) if long else None,
                long=_tier(long) if long else None,
                valid_from=_day(e.get("from")),
                valid_until=_day(e.get("until")),
                source=e["source"],
                verified_on=e["verifiedOn"],
            )
        )
    return Table(version=str(raw["version"]), currency=str(raw["currency"]), prices=tuple(prices))


@cache
def table() -> Table:
    text = resources.files(__package__).joinpath("prices.json").read_text(encoding="utf-8")
    return parse(json.loads(text))


@dataclass(frozen=True)
class Estimate:
    """USD for one or more model calls, or None with the reason; `table` is the price table version used."""

    usd: float | None
    note: str
    calls: int = 0

    def out(self) -> dict[str, Any]:
        return {
            "usd": self.usd,
            "estimated": True,
            "prices": self.note if self.usd is not None else None,
            "reason": None if self.usd is not None else self.note,
            "notIncluded": list(NOT_INCLUDED),
        }


def call_cost(
    provider: str | None,
    model: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    at: datetime | None = None,
    prices: Table | None = None,
) -> Estimate:
    t = prices or table()
    if not provider or not model:
        return Estimate(None, "unknown model")
    if input_tokens is None or output_tokens is None:
        return Estimate(None, f"tokens not reported for {provider}/{normalize(model)}")
    on = (at or datetime.now(UTC)).astimezone(UTC).date()
    price = t.find(provider, model, on)
    if price is None or price.kind != "chat":
        return Estimate(None, f"no price for {provider}/{normalize(model)} in table {t.version}")
    tier = price.tier(input_tokens)
    usd = (input_tokens * tier.input + output_tokens * tier.output) / PER
    return Estimate(usd, t.version, 1)


def total(parts: list[Estimate], prices: Table | None = None) -> Estimate:
    """Sum of priced calls; None with the first reason when any call has no estimate (never a partial total)."""
    t = prices or table()
    if not parts:
        return Estimate(0.0, t.version, 0)  # no model call (e.g. blocked by the input check): nothing to pay
    missing = next((p for p in parts if p.usd is None), None)
    if missing is not None:
        return Estimate(None, missing.note)
    return Estimate(round(sum(p.usd or 0.0 for p in parts), 10), t.version, sum(p.calls for p in parts))


def run_cost(provider: str | None, spans: list[dict[str, Any]], at: datetime | None = None, prices: Table | None = None) -> Estimate:
    """Estimate for a run from its `model.generate` spans (model and tokens of each call). A span names its own
    provider when the run used more than one (model fallback, ADR-0039). A call that failed without reporting tokens
    (a timeout, a 429, a 5xx) cannot be priced: it is left out and the note says how many were."""
    calls = [s for s in spans if s.get("name") == "model.generate"]
    priced, unreported = [], 0
    for s in calls:
        a = s.get("attributes") or {}
        if s.get("status", "ok") != "ok" and a.get("inputTokens") is None:
            unreported += 1
            continue
        priced.append(call_cost(a.get("provider") or provider, a.get("model"), a.get("inputTokens"), a.get("outputTokens"), at, prices))
    estimate = total(priced, prices)
    if unreported and estimate.usd is not None:
        return Estimate(estimate.usd, f"{estimate.note}; {unreported} failed call(s) reported no tokens, not priced", estimate.calls)
    return estimate


def has_price(provider: str | None, model: str | None, at: datetime | None = None) -> bool:
    if not provider or not model:
        return False
    p = table().find(provider, model, (at or datetime.now(UTC)).date())
    return p is not None and p.kind == "chat"
