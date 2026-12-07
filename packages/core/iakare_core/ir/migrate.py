"""Explicit IR migrations. v1alpha1 documents are legacy and importable (spec 13)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from iakare_core.ir.models import API_VERSION_V1, API_VERSION_V2, API_VERSION_V2_LEGACY, StackSpec

# (componentRef, port) -> edge kind declared by the registry, or None when unknown.
PortKindResolver = Callable[[str, str], str | None]


class MigrationError(ValueError):
    pass


def migrate_v1_to_v2(doc: dict[str, Any], port_kind: PortKindResolver | None = None) -> tuple[dict[str, Any], list[str]]:
    """Convert a v1alpha1 mapping into v2alpha1. Returns the new mapping and human-readable notes."""
    if doc.get("apiVersion") != API_VERSION_V1:
        raise MigrationError("not a v1alpha1 document")
    out = copy.deepcopy(doc)
    notes: list[str] = [f"migrated from {API_VERSION_V1} to {API_VERSION_V2}"]
    out["apiVersion"] = API_VERSION_V2
    out.setdefault("subgraphs", [])
    out.setdefault("entrypoints", [])

    refs = {n.get("id"): n.get("componentRef") for n in out.get("nodes", []) if isinstance(n, dict)}
    if port_kind is not None:
        for edge in out.get("edges", []):
            if not isinstance(edge, dict):
                continue
            target = edge.get("target") or {}
            ref = refs.get(target.get("node"))
            if not ref:
                continue
            declared = port_kind(ref, target.get("port", ""))
            if declared and declared != edge.get("kind", "data"):
                notes.append(f"edge {edge.get('id')}: kind {edge.get('kind', 'data')!r} -> {declared!r} (port contract)")
                edge["kind"] = declared

    prov = out.get("provenance") or {}
    out["provenance"] = {
        "origin": prov.get("origin", "imported"),
        "planner": prov.get("planner"),
        "migratedFrom": API_VERSION_V1,
        "notes": notes[:],
    }
    return out, notes


def upgrade_document(doc: dict[str, Any], port_kind: PortKindResolver | None = None) -> tuple[dict[str, Any], list[str]]:
    """Bring any supported document to the current apiVersion (no-op for v2alpha1)."""
    version = doc.get("apiVersion")
    if version == API_VERSION_V2:
        return doc, []
    if version == API_VERSION_V2_LEGACY:
        return {**doc, "apiVersion": API_VERSION_V2}, [f"apiVersion renamed from {API_VERSION_V2_LEGACY} to {API_VERSION_V2}"]
    if version == API_VERSION_V1:
        return migrate_v1_to_v2(doc, port_kind)
    supported = ", ".join([API_VERSION_V1, API_VERSION_V2_LEGACY, API_VERSION_V2])
    raise MigrationError(f"unsupported apiVersion {version!r}; supported: {supported}")


def parse_stack(doc: dict[str, Any], port_kind: PortKindResolver | None = None) -> tuple[StackSpec, list[str]]:
    upgraded, notes = upgrade_document(doc, port_kind)
    return StackSpec.model_validate(upgraded), notes
