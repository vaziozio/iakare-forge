"""Architecture IR: models, canonical form, hashing, IO and migrations."""

from evalmesh_core.ir.canonical import canonical_json, content_hash, semantic_hash
from evalmesh_core.ir.models import (
    API_VERSION_V1,
    API_VERSION_V2,
    Edge,
    EdgeKind,
    Node,
    StackSpec,
    SubgraphInstance,
    parse_component_ref,
)

__all__ = [
    "API_VERSION_V1",
    "API_VERSION_V2",
    "Edge",
    "EdgeKind",
    "Node",
    "StackSpec",
    "SubgraphInstance",
    "canonical_json",
    "content_hash",
    "parse_component_ref",
    "semantic_hash",
]
