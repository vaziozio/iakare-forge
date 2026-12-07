"""Canonical JSON and hashes (ADR-0002)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from evalmesh_core.ir.models import StackSpec

# Identity/bookkeeping fields: the same architecture copied to another stack/project hashes identically.
_IDENTITY_METADATA = ("id", "project", "revision")
_ID_SORTED_LISTS = ("nodes", "edges", "subgraphs", "entrypoints", "policies", "publicPorts")


def _sort_lists(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, raw in obj.items():
            value = _sort_lists(raw)
            if key in _ID_SORTED_LISTS and isinstance(value, list):
                value = sorted(value, key=lambda item: str(item.get("id", "")) if isinstance(item, dict) else "")
            out[key] = value
        return out
    if isinstance(obj, list):
        return [_sort_lists(v) for v in obj]
    return obj


def _strip_layout(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_layout(v) for k, v in obj.items() if k != "layout"}
    if isinstance(obj, list):
        return [_strip_layout(v) for v in obj]
    return obj


def canonical_json(data: Any) -> str:
    """Deterministic JSON: sorted keys, compact separators, UTF-8 preserved."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _dump(stack: StackSpec) -> dict[str, Any]:
    return stack.model_dump(mode="json")


def semantic_view(stack: StackSpec) -> dict[str, Any]:
    data = _strip_layout(_dump(stack))
    for key in _IDENTITY_METADATA:
        data["metadata"].pop(key, None)
    data.pop("provenance", None)
    result: dict[str, Any] = _sort_lists(data)
    return result


def semantic_hash(stack: StackSpec) -> str:
    """SHA-256 of the semantic view: excludes layout, identity/revision metadata and provenance."""
    return "sha256:" + hashlib.sha256(canonical_json(semantic_view(stack)).encode("utf-8")).hexdigest()


def content_hash(stack: StackSpec) -> str:
    """SHA-256 including layout and provenance but excluding the revision counter."""
    data = _dump(stack)
    for key in _IDENTITY_METADATA:
        data["metadata"].pop(key, None)
    return "sha256:" + hashlib.sha256(canonical_json(_sort_lists(data)).encode("utf-8")).hexdigest()
