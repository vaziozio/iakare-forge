"""Semantic diff between two architectures (ADR-0035)."""

from __future__ import annotations

import copy
import random
from typing import Any

from iakare_core.ir.diff import diff_specs
from iakare_core.ir.models import StackSpec


def _spec(doc: dict[str, Any]) -> StackSpec:
    return StackSpec.model_validate(doc)


def _by(diff: Any, kind: str, item_id: str) -> Any:
    return next(c for c in diff.changes if c.kind == kind and c.id == item_id)


def test_same_document_is_identical(stack_doc):
    diff = diff_specs(_spec(stack_doc), _spec(copy.deepcopy(stack_doc)))
    assert diff.identical and diff.changes == []
    assert diff.beforeHash == diff.afterHash
    assert not diff.layoutChanged and not diff.provenanceChanged


def test_order_and_identity_metadata_do_not_count(stack_doc):
    other = copy.deepcopy(stack_doc)
    rnd = random.Random(3)
    rnd.shuffle(other["nodes"])
    rnd.shuffle(other["edges"])
    other["metadata"]["revision"] = 9
    other["metadata"]["id"] = "another-id"
    diff = diff_specs(_spec(stack_doc), _spec(other))
    assert diff.identical and diff.changes == []
    assert not diff.layoutChanged


def test_layout_only_change_is_flagged_not_listed(stack_doc):
    other = copy.deepcopy(stack_doc)
    other["layout"] = {other["nodes"][0]["id"]: {"x": 999, "y": 1}}
    diff = diff_specs(_spec(stack_doc), _spec(other))
    assert diff.identical and diff.changes == []
    assert diff.layoutChanged


def test_provenance_only_change_is_flagged_not_listed(stack_doc):
    other = copy.deepcopy(stack_doc)
    other.setdefault("provenance", {})["notes"] = ["edited by hand"]
    diff = diff_specs(_spec(stack_doc), _spec(other))
    assert diff.identical and diff.provenanceChanged


def test_node_added_removed_and_config_changed(stack_doc):
    other = copy.deepcopy(stack_doc)
    first, second = other["nodes"][0], other["nodes"][1]
    first["config"] = {**first.get("config", {}), "diffProbe": 7}
    first["label"] = "Renamed"
    removed_id = second["id"]
    other["nodes"] = [n for n in other["nodes"] if n["id"] != removed_id]
    other["edges"] = [e for e in other["edges"] if removed_id not in (e["source"]["node"], e["target"]["node"])]
    other["entrypoints"] = [e for e in other.get("entrypoints", []) if e["node"] != removed_id]
    other["nodes"].append({"id": "extra_alert", "componentRef": "alert.webhook@1.0.0"})
    diff = diff_specs(_spec(stack_doc), _spec(other))

    assert not diff.identical
    changed = _by(diff, "node", first["id"])
    assert changed.op == "changed"
    fields = {f.field: f for f in changed.fields}
    assert fields["config.diffProbe"].op == "added" and fields["config.diffProbe"].after == 7
    assert fields["label"].after == "Renamed"
    assert _by(diff, "node", removed_id).op == "removed"
    added = _by(diff, "node", "extra_alert")
    assert added.op == "added" and added.summary == "alert.webhook@1.0.0"
    removed_edges = [c for c in diff.changes if c.kind == "edge"]
    assert removed_edges and all(c.op == "removed" and "→" in c.summary for c in removed_edges)


def test_edge_retarget_lists_the_port(stack_doc):
    other = copy.deepcopy(stack_doc)
    edge = other["edges"][0]
    edge["target"]["port"] = "elsewhere"
    diff = diff_specs(_spec(stack_doc), _spec(other))
    change = _by(diff, "edge", edge["id"])
    assert [(f.field, f.before, f.after) for f in change.fields] == [("target.port", stack_doc["edges"][0]["target"]["port"], "elsewhere")]


def test_architecture_fields(stack_doc):
    other = copy.deepcopy(stack_doc)
    other["metadata"]["description"] = "new description"
    other["runtime"] = {**other.get("runtime", {}), "diffProbe": True}
    diff = diff_specs(_spec(stack_doc), _spec(other))
    arch = _by(diff, "architecture", "")
    fields = {f.field: f for f in arch.fields}
    assert fields["metadata.description"].after == "new description"
    assert fields["runtime.diffProbe"].op == "added"


def test_empty_dict_counts_and_is_not_reported_twice(stack_doc):
    other = copy.deepcopy(stack_doc)
    node = other["nodes"][0]
    node["config"] = {**node.get("config", {}), "nested": {}}
    diff = diff_specs(_spec(stack_doc), _spec(other))
    assert not diff.identical
    assert [f.field for f in _by(diff, "node", node["id"]).fields] == ["config.nested"]

    deeper = copy.deepcopy(other)
    deeper["nodes"][0]["config"]["nested"] = {"inner": {"x": 1}}
    fields = _by(diff_specs(_spec(other), _spec(deeper)), "node", node["id"]).fields
    assert [(f.field, f.op) for f in fields] == [("config.nested.inner.x", "added")]


def _with_subgraph(doc: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    out["subgraphs"] = [
        {
            "id": "grp",
            "label": "Group",
            "nodes": [{"id": "inner_alert", "componentRef": "alert.webhook@1.0.0", "config": {"a": 1}}],
            "subgraphs": [{"id": "deep", "nodes": [{"id": "deep_alert", "componentRef": "alert.webhook@1.0.0"}]}],
        }
    ]
    return out


def test_subgraph_changes_carry_their_path(stack_doc):
    before = _with_subgraph(stack_doc)
    after = copy.deepcopy(before)
    after["subgraphs"][0]["label"] = "Renamed group"
    after["subgraphs"][0]["nodes"][0]["config"]["a"] = 2
    after["subgraphs"][0]["subgraphs"][0]["nodes"] = []
    diff = diff_specs(_spec(before), _spec(after))

    group = _by(diff, "subgraph", "grp")
    assert [f.field for f in group.fields] == ["label"]  # its nodes are reported on their own
    inner = _by(diff, "node", "inner_alert")
    assert inner.path == ["grp"] and inner.fields[0].before == 1 and inner.fields[0].after == 2
    deep = _by(diff, "node", "deep_alert")
    assert deep.path == ["grp", "deep"] and deep.op == "removed"


def test_removed_subgraph_is_one_change(stack_doc):
    before = _with_subgraph(stack_doc)
    diff = diff_specs(_spec(before), _spec(stack_doc))
    assert [(c.kind, c.op, c.id) for c in diff.changes] == [("subgraph", "removed", "grp")]


def test_empty_diff_matches_hash_equality_on_random_edits(stack_doc):
    rnd = random.Random(11)
    for _ in range(30):
        other = copy.deepcopy(stack_doc)
        node = rnd.choice(other["nodes"])
        if rnd.random() < 0.5:
            node["enabled"] = not node.get("enabled", True)
        else:
            rnd.shuffle(other["nodes"])
        diff = diff_specs(_spec(stack_doc), _spec(other))
        assert diff.identical == (diff.changes == [])
