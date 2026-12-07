from __future__ import annotations

import pytest

from evalmesh_core.ir.yaml_io import MAX_DOCUMENT_BYTES, DocumentError, dump_json, dump_yaml, load_document


def test_rejects_python_tags():
    with pytest.raises(DocumentError):
        load_document("a: !!python/object/apply:os.system ['echo pwned']\n")


def test_rejects_aliases_billion_laughs():
    doc = 'a: &a ["x","x"]\nb: &b [*a,*a]\nc: [*b,*b]\n'
    with pytest.raises(DocumentError, match=r"(alias|anchor)"):
        load_document(doc)


def test_rejects_duplicate_keys():
    with pytest.raises(DocumentError, match="duplicate key"):
        load_document("a: 1\na: 2\n")


def test_rejects_non_mapping_root():
    with pytest.raises(DocumentError):
        load_document("- 1\n- 2\n")


def test_rejects_oversize():
    with pytest.raises(DocumentError, match="exceeds"):
        load_document("a: " + "x" * (MAX_DOCUMENT_BYTES + 1))


def test_rejects_deep_nesting():
    with pytest.raises(DocumentError, match="nesting"):
        load_document("a: " + "[" * 40 + "]" * 40)


def test_json_and_yaml_roundtrip():
    data = {"b": [1, 2], "a": {"ç": "ü"}}
    assert load_document(dump_yaml(data)) == data
    assert load_document(dump_json(data)) == data
    assert load_document(dump_json(data), "json") == data


def test_invalid_json():
    with pytest.raises(DocumentError, match="invalid JSON"):
        load_document("{bad", "json")
