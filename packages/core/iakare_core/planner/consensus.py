"""Consensus over several planner samples (ADR-0016).

A planner model can answer the same description differently from one call to the next, and some providers do not
let the caller lower the temperature. So the planner is asked several times and each item is voted on separately:
every answer, every suggested template, every feature switch and every setting change. Only what a majority of the
samples agrees on is kept. A numeric setting proposed by at least three samples with different values takes the
median, which is always one of the proposed values. Anything else is left out and reported with what was proposed,
so the user sees where the description was ambiguous instead of getting one sample's guess.
"""

from __future__ import annotations

import json
from collections import Counter
from statistics import median_low
from typing import Any, Literal

from pydantic import BaseModel

from iakare_core.planner.assist import FIELDS, Proposal
from iakare_core.planner.wizard import Features, SettingChange, TemplateAdjustment

Status = Literal["unanimous", "majority", "median", "single", "no_majority", "minority"]
_RANK = {"low": 0, "medium": 1, "high": 2}


class Item(BaseModel):
    """How the samples voted on one item, and what was kept."""

    target: str  # "priority", "template.robust", "robust:feature.memory", "robust:parser.maxPages"
    status: Status
    kept: bool  # True: the value below is used; False: nothing from the planner is used for this item
    value: Any = None
    proposals: list[Any]  # what each proposing sample said, in sample order (None: the sample left it out)
    support: int  # samples agreeing with the kept value (0 when nothing was kept)
    samples: int
    resolvedBy: Literal["planner", "rules", "template"] = "planner"


class Consensus(BaseModel):
    requested: int
    samples: int  # valid samples that voted
    fields: list[Item]
    templates: list[Item]
    adjustments: list[Item]

    @property
    def unresolved(self) -> list[Item]:
        return [i for i in self.fields + self.templates + self.adjustments if i.status == "no_majority"]


def _key(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def _vote(values: list[Any], n: int) -> tuple[Any, int] | None:
    """(value, count) of the most common value when it reaches a majority of n samples."""
    if not values:
        return None
    counts = Counter(_key(v) for v in values)
    top, count = counts.most_common(1)[0]
    if count < n // 2 + 1:
        return None
    return next(v for v in values if _key(v) == top), count


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _status(count: int, n: int) -> Status:
    return "unanimous" if count == n else "majority"


def _merge_fields(ps: list[Proposal], rules: Proposal, n: int) -> tuple[dict[str, Any], list[Item]]:
    req: dict[str, Any] = {}
    items: list[Item] = []
    names = [p.requirements.name for p in ps if p.requirements.name]
    if names:
        req["name"] = Counter(names).most_common(1)[0][0]
    for key in FIELDS:
        fields = [getattr(p.requirements, key) for p in ps]
        said = [None if f is None else f.value for f in fields]
        if n == 1:
            if fields[0] is not None:
                req[key] = fields[0].model_dump()
                items.append(Item(target=key, status="single", kept=True, value=said[0], proposals=said, support=1, samples=1))
            continue
        won = _vote(said, n)
        if won is not None:
            value, count = won
            if value is None:  # most samples left it out: unknown from the description
                if any(s is not None for s in said):
                    items.append(Item(target=key, status=_status(count, n), kept=False, proposals=said, support=count, samples=n))
                continue
            agreeing = [f for f in fields if f is not None and _key(f.value) == _key(value)]
            stated = sum(f.origin == "stated" for f in agreeing)
            req[key] = {
                "value": value,
                "confidence": min((f.confidence for f in agreeing), key=_RANK.__getitem__),
                "origin": "stated" if stated * 2 > len(agreeing) else "inferred",
            }
            items.append(Item(target=key, status=_status(count, n), kept=True, value=value, proposals=said, support=count, samples=n))
            continue
        numbers = [s for s in said if isinstance(s, int) and not isinstance(s, bool)]
        if key == "expectedDailyUsers" and len(numbers) >= 3:
            value = median_low(numbers)
            req[key] = {"value": value, "confidence": "low", "origin": "inferred"}
            items.append(Item(target=key, status="median", kept=True, value=value, proposals=said, support=numbers.count(value), samples=n))
            continue
        # No majority: the keyword rules decide when they found the answer in the text, otherwise the form default.
        fallback = getattr(rules.requirements, key)
        if fallback is not None and (fallback.origin == "stated" or key == "useCase"):
            req[key] = fallback.model_dump()
            items.append(
                Item(
                    target=key,
                    status="no_majority",
                    kept=False,
                    value=fallback.value,
                    proposals=said,
                    support=0,
                    samples=n,
                    resolvedBy="rules",
                )
            )
        else:
            items.append(Item(target=key, status="no_majority", kept=False, proposals=said, support=0, samples=n, resolvedBy="template"))
    return req, items


def _merge_adjustment(tier: str, adjusts: list[TemplateAdjustment | None], n: int) -> tuple[TemplateAdjustment | None, list[Item]]:
    items: list[Item] = []
    features: dict[str, bool] = {}
    reasons: dict[str, str] = {}
    for name in Features.model_fields:
        votes = [(a, getattr(a.features, name)) for a in adjusts if a is not None and getattr(a.features, name) is not None]
        if not votes:
            continue
        proposals = [v for _, v in votes]
        target = f"{tier}:feature.{name}"
        won = _vote(proposals, n) if n > 1 else None
        if won is None:
            status: Status = "single" if n == 1 else "minority" if len(votes) < n // 2 + 1 else "no_majority"
            items.append(Item(target=target, status=status, kept=False, proposals=proposals, support=0, samples=n, resolvedBy="template"))
            continue
        value, count = won
        features[name] = value
        why = next((a.featureReasons.get(name, "") for a, v in votes if v == value and a.featureReasons.get(name)), "")
        if why:
            reasons[name] = why
        items.append(Item(target=target, status=_status(count, n), kept=True, value=value, proposals=proposals, support=count, samples=n))

    by_setting: dict[tuple[str, str], list[SettingChange]] = {}
    for a in adjusts:
        if a is None:
            continue
        latest = {(c.node, c.key): c for c in a.settings}  # one vote per sample: its last change of the key
        for k, c in latest.items():
            by_setting.setdefault(k, []).append(c)
    settings: list[SettingChange] = []
    for (node, key), changes in by_setting.items():
        target = f"{tier}:{node}.{key}"
        proposals = [c.value for c in changes]
        if n == 1:
            items.append(Item(target=target, status="single", kept=False, proposals=proposals, support=0, samples=1, resolvedBy="template"))
            continue
        if len(changes) < n // 2 + 1:
            items.append(
                Item(target=target, status="minority", kept=False, proposals=proposals, support=0, samples=n, resolvedBy="template")
            )
            continue
        won = _vote(proposals, n)
        if won is not None:
            value, count = won
            chosen = next(c for c in changes if _key(c.value) == _key(value))
            settings.append(chosen)
            items.append(
                Item(target=target, status=_status(count, n), kept=True, value=value, proposals=proposals, support=count, samples=n)
            )
        elif len(changes) >= 3 and all(_is_number(v) for v in proposals):
            value = median_low(proposals)
            chosen = next(c for c in changes if c.value == value)
            settings.append(chosen)
            items.append(
                Item(target=target, status="median", kept=True, value=value, proposals=proposals, support=proposals.count(value), samples=n)
            )
        else:
            items.append(
                Item(target=target, status="no_majority", kept=False, proposals=proposals, support=0, samples=n, resolvedBy="template")
            )
    if not features and not settings:
        return None, items
    return TemplateAdjustment(features=Features(**features), featureReasons=reasons, settings=settings[:12]), items


def merge(proposals: list[Proposal], rules: Proposal, requested: int | None = None) -> tuple[Proposal, Consensus]:
    """One proposal from several valid samples, voted item by item, and the record of every vote."""
    if not proposals:
        raise ValueError("merge needs at least one valid sample")
    ps, n = proposals, len(proposals)
    requirements, field_items = _merge_fields(ps, rules, n)

    order: list[str] = []
    for p in ps:
        order += [c.template for c in p.suggestedTemplates if c.template not in order]
    template_items: list[Item] = []
    kept: list[tuple[int, float, str]] = []
    for tier in order:
        positions = [i for p in ps for i, c in enumerate(p.suggestedTemplates) if c.template == tier]
        count = len(positions)
        if n == 1 or count >= n // 2 + 1:
            status: Status = "single" if n == 1 else _status(count, n)
            kept.append((-count, sum(positions) / count, tier))
            template_items.append(
                Item(target=f"template.{tier}", status=status, kept=True, value=tier, proposals=[tier] * count, support=count, samples=n)
            )
        else:
            template_items.append(
                Item(
                    target=f"template.{tier}",
                    status="minority",
                    kept=False,
                    proposals=[tier] * count,
                    support=0,
                    samples=n,
                    resolvedBy="template",
                )
            )
    choices: list[dict[str, Any]] = []
    adjustment_items: list[Item] = []
    for _, _, tier in sorted(kept):
        suggested = [next((c for c in p.suggestedTemplates if c.template == tier), None) for p in ps]
        why = next(c.why for c in suggested if c is not None)
        adjust, items = _merge_adjustment(tier, [c.adjust if c else None for c in suggested], n)
        adjustment_items += items
        choice: dict[str, Any] = {"template": tier, "why": why}
        if adjust is not None:
            choice["adjust"] = adjust.model_dump(exclude_none=True)
        choices.append(choice)
    if not choices:  # no template reached a majority: the rules' suggestion, labelled as such
        choices = [c.model_dump(exclude_none=True) for c in rules.suggestedTemplates]
        for item in template_items:
            item.resolvedBy = "rules"
            item.status = "no_majority"

    # Free-text assumptions and gaps come from the sample closest to the merged answers.
    def agreement(p: Proposal) -> int:
        return sum(
            1
            for k in FIELDS
            if getattr(p.requirements, k) is not None
            and k in requirements
            and _key(getattr(p.requirements, k).value) == _key(requirements[k]["value"])
        )

    closest = max(ps, key=agreement)
    merged = Proposal.model_validate(
        {
            "requirements": requirements,
            "suggestedTemplates": choices[:3],
            "assumptions": closest.assumptions,
            "missingInputs": closest.missingInputs,
        }
    )
    return merged, Consensus(
        requested=requested or n, samples=n, fields=field_items, templates=template_items, adjustments=adjustment_items
    )
