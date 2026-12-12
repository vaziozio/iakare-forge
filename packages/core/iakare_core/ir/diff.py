"""Semantic diff between two architectures (ADR-0035).

The diff follows the semantic hash (ADR-0002): items are matched by id, order and layout do not count, and the
identity metadata and provenance are left out. So an empty diff and equal semantic hashes always go together.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from iakare_core.ir.canonical import _dump, semantic_hash, semantic_view
from iakare_core.ir.models import StackSpec

ItemKind = Literal["architecture", "node", "edge", "subgraph", "entrypoint", "policy", "publicPort"]
Op = Literal["added", "removed", "changed"]

# Lists whose items carry an id, in the order changes are reported.
_KEYED: dict[str, ItemKind] = {
    "nodes": "node",
    "edges": "edge",
    "subgraphs": "subgraph",
    "entrypoints": "entrypoint",
    "policies": "policy",
    "publicPorts": "publicPort",
}
# Top-level keys that are fixed by the schema and never differ between two valid v2 documents.
_FIXED = ("apiVersion", "kind")
_ABSENT = object()


class FieldChange(BaseModel):
    field: str  # dotted path inside the item, e.g. "config.topK"
    op: Op
    before: Any = None
    after: Any = None


class ItemChange(BaseModel):
    kind: ItemKind
    op: Op
    id: str  # "" for the architecture itself
    path: list[str] = Field(default_factory=list)  # enclosing subgraph ids, outermost first
    summary: str = ""  # componentRef, "a.out → b.in", rule…: what the item is, for display
    fields: list[FieldChange] = Field(default_factory=list)


class StackDiff(BaseModel):
    identical: bool  # semantic hashes are equal
    beforeHash: str
    afterHash: str
    changes: list[ItemChange] = Field(default_factory=list)
    layoutChanged: bool = False
    provenanceChanged: bool = False


def _flatten(value: Any, prefix: str, out: dict[str, Any]) -> None:
    # Dicts are walked so a change shows as "config.topK". An empty dict is kept as a value of its own (it is part of
    # the semantic hash); lists without ids are one value.
    if isinstance(value, dict) and (value or not prefix):
        for key, inner in value.items():
            _flatten(inner, f"{prefix}.{key}" if prefix else str(key), out)
    else:
        out[prefix] = value


def _field_changes(before: dict[str, Any], after: dict[str, Any], skip: tuple[str, ...]) -> list[FieldChange]:
    flat_b: dict[str, Any] = {}
    flat_a: dict[str, Any] = {}
    _flatten({k: v for k, v in before.items() if k not in skip}, "", flat_b)
    _flatten({k: v for k, v in after.items() if k not in skip}, "", flat_a)
    out: list[FieldChange] = []
    for key in sorted(flat_b.keys() | flat_a.keys()):
        b = flat_b.get(key, _ABSENT)
        a = flat_a.get(key, _ABSENT)
        if b is _ABSENT:
            out.append(FieldChange(field=key, op="added", after=a))
        elif a is _ABSENT:
            out.append(FieldChange(field=key, op="removed", before=b))
        elif a != b:
            out.append(FieldChange(field=key, op="changed", before=b, after=a))
    # "config: {}" next to "config.topK added" says the same thing twice: keep the specific one.
    parts = [c.field.split(".") for c in out]
    nested = {".".join(p[:i]) for p in parts for i in range(1, len(p))}
    return [c for c in out if not (c.field in nested and (c.before == {} or c.after == {}))]


def _endpoint(e: dict[str, Any]) -> str:
    return f"{e.get('node', '?')}.{e.get('port', '?')}"


def _summary(kind: ItemKind, item: dict[str, Any]) -> str:
    if kind == "node":
        return str(item.get("componentRef", ""))
    if kind == "edge":
        return f"{_endpoint(item.get('source', {}))} → {_endpoint(item.get('target', {}))}"
    if kind == "subgraph":
        return str(item.get("templateRef") or item.get("label") or "")
    if kind == "entrypoint":
        return f"{item.get('node', '?')}.{item.get('port', '?')}"
    if kind == "policy":
        return str(item.get("rule", ""))
    if kind == "publicPort":
        return str(item.get("direction", ""))
    return ""


def _walk(before: dict[str, Any], after: dict[str, Any], path: list[str], out: list[ItemChange]) -> None:
    for key, kind in _KEYED.items():
        b_items = {str(i["id"]): i for i in before.get(key, []) if isinstance(i, dict)}
        a_items = {str(i["id"]): i for i in after.get(key, []) if isinstance(i, dict)}
        for item_id in sorted(b_items.keys() | a_items.keys()):
            b = b_items.get(item_id)
            a = a_items.get(item_id)
            if b is None and a is not None:
                out.append(ItemChange(kind=kind, op="added", id=item_id, path=path, summary=_summary(kind, a)))
            elif a is None and b is not None:
                out.append(ItemChange(kind=kind, op="removed", id=item_id, path=path, summary=_summary(kind, b)))
            elif a is not None and b is not None:
                skip = ("id", *_KEYED) if kind == "subgraph" else ("id",)
                fields = _field_changes(b, a, skip)
                if fields:
                    out.append(ItemChange(kind=kind, op="changed", id=item_id, path=path, summary=_summary(kind, a), fields=fields))
                if kind == "subgraph":
                    _walk(b, a, [*path, item_id], out)


def _layouts(obj: Any, out: list[Any]) -> list[Any]:
    # Every layout dict in document order; ids sort lists first, so reordering alone does not count as a move.
    if isinstance(obj, dict):
        for key in sorted(obj):
            if key == "layout":
                out.append(obj[key])
            else:
                _layouts(obj[key], out)
    elif isinstance(obj, list):
        items = sorted(obj, key=lambda i: str(i.get("id", "")) if isinstance(i, dict) else "")
        for item in items:
            _layouts(item, out)
    return out


def diff_specs(before: StackSpec, after: StackSpec) -> StackDiff:
    """What changed from `before` to `after`, item by item (ADR-0035)."""
    view_b = semantic_view(before)
    view_a = semantic_view(after)
    changes: list[ItemChange] = []
    top = _field_changes(view_b, view_a, (*_FIXED, *_KEYED))
    if top:
        changes.append(ItemChange(kind="architecture", op="changed", id="", fields=top))
    _walk(view_b, view_a, [], changes)
    dump_b, dump_a = _dump(before), _dump(after)
    hash_b, hash_a = semantic_hash(before), semantic_hash(after)
    return StackDiff(
        identical=hash_b == hash_a,
        beforeHash=hash_b,
        afterHash=hash_a,
        changes=changes,
        layoutChanged=_layouts(dump_b, []) != _layouts(dump_a, []),
        provenanceChanged=dump_b.get("provenance") != dump_a.get("provenance"),
    )
