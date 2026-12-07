from __future__ import annotations

import copy
import random

import pytest
from pydantic import ValidationError

from evalmesh_core.ir.canonical import canonical_json, content_hash, semantic_hash
from evalmesh_core.ir.models import StackSpec, parse_component_ref


def test_example_parses(stack_doc):
    spec = StackSpec.model_validate(stack_doc)
    assert spec.apiVersion == "evalmesh.io/v2alpha1"
    assert len(spec.nodes) == 21
    assert len(spec.edges) == 28


def test_hash_is_deterministic_and_prefixed(stack_doc):
    a = semantic_hash(StackSpec.model_validate(stack_doc))
    b = semantic_hash(StackSpec.model_validate(copy.deepcopy(stack_doc)))
    assert a == b
    assert a.startswith("sha256:") and len(a) == 71


def test_hash_ignores_node_and_edge_order(stack_doc):
    base = semantic_hash(StackSpec.model_validate(stack_doc))
    shuffled = copy.deepcopy(stack_doc)
    rnd = random.Random(7)
    rnd.shuffle(shuffled["nodes"])
    rnd.shuffle(shuffled["edges"])
    assert semantic_hash(StackSpec.model_validate(shuffled)) == base


def test_hash_ignores_key_order(stack_doc):
    base = semantic_hash(StackSpec.model_validate(stack_doc))
    reordered = {k: stack_doc[k] for k in reversed(list(stack_doc))}
    assert semantic_hash(StackSpec.model_validate(reordered)) == base


def test_layout_revision_and_provenance_do_not_change_semantic_hash(stack_doc):
    spec = StackSpec.model_validate(stack_doc)
    base = semantic_hash(spec)
    base_content = content_hash(spec)
    moved = copy.deepcopy(stack_doc)
    moved["layout"] = {"agent": {"x": 999, "y": -5, "collapsed": True}}
    moved["metadata"]["revision"] = 42
    moved["provenance"] = {"origin": "wizard", "planner": "fixture"}
    moved_spec = StackSpec.model_validate(moved)
    assert semantic_hash(moved_spec) == base
    assert content_hash(moved_spec) != base_content


def test_semantic_edit_changes_hash(stack_doc):
    base = semantic_hash(StackSpec.model_validate(stack_doc))
    edited = copy.deepcopy(stack_doc)
    next(n for n in edited["nodes"] if n["id"] == "retrieve")["config"]["topK"] = 6
    assert semantic_hash(StackSpec.model_validate(edited)) != base


def test_canonical_json_sorted_and_compact():
    assert canonical_json({"b": 1, "a": [1, {"d": 2, "c": "é"}]}) == '{"a":[1,{"c":"é","d":2}],"b":1}'


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["nodes"][0].__setitem__("componentRef", "not a ref"),
        lambda d: d["nodes"][0].__setitem__("unknownField", 1),
        lambda d: d["nodes"][3]["credentialRefs"].__setitem__("api", "plain-value"),
        lambda d: d["edges"][0].__setitem__("kind", "magic"),
        lambda d: d["nodes"][0].__setitem__("id", "1bad"),
        lambda d: d.__setitem__("apiVersion", "evalmesh.io/v9"),
    ],
)
def test_schema_rejects_invalid(stack_doc, mutation):
    mutation(stack_doc)
    with pytest.raises(ValidationError):
        StackSpec.model_validate(stack_doc)


def test_parse_component_ref():
    assert parse_component_ref("model.gemini@0.1.0") == ("model.gemini", "0.1.0")
    with pytest.raises(ValueError):
        parse_component_ref("gemini")


def test_identity_metadata_excluded_from_hashes(stack_doc):
    spec = StackSpec.model_validate(stack_doc)
    other = copy.deepcopy(stack_doc)
    other["metadata"].update(id="another", project="p2", revision=3)
    o = StackSpec.model_validate(other)
    assert semantic_hash(o) == semantic_hash(spec)
    assert content_hash(o) == content_hash(spec)
