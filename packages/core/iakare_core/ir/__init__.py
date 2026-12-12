"""Architecture IR: models, canonical form, hashing, IO and migrations."""

from iakare_core.ir.canonical import canonical_json, content_hash, semantic_hash
from iakare_core.ir.diff import StackDiff, diff_specs
from iakare_core.ir.models import (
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
    "StackDiff",
    "StackSpec",
    "SubgraphInstance",
    "canonical_json",
    "content_hash",
    "diff_specs",
    "parse_component_ref",
    "semantic_hash",
]
