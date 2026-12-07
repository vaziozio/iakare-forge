from __future__ import annotations

import pytest

from iakare_core.harness.validate import validate_document
from iakare_core.ir.migrate import MigrationError, upgrade_document


def test_legacy_migrates_and_validates(legacy_doc, registry):
    stack, report = validate_document(legacy_doc, registry)
    assert stack is not None
    assert stack.apiVersion == "iakare-forge/v2alpha1"
    assert stack.provenance.migratedFrom == "evalmesh.io/v1alpha1"
    assert report.counts["blocker"] == 0
    e1 = next(e for e in stack.edges if e.id == "e1")
    assert e1.kind.value == "telemetry"
    assert any("e1" in n for n in report.notes)


def test_layout_preserved_by_migration(legacy_doc, registry):
    stack, _ = validate_document(legacy_doc, registry)
    assert stack is not None
    assert stack.layout["gate"].x == 850


def test_unsupported_version():
    with pytest.raises(MigrationError):
        upgrade_document({"apiVersion": "iakare.io/v0"})


def test_v2_is_noop(stack_doc):
    out, notes = upgrade_document(stack_doc)
    assert out is stack_doc and notes == []


def test_legacy_v2_name_is_renamed_without_other_changes(stack_doc) -> None:
    from iakare_core.ir.migrate import parse_stack
    from iakare_core.ir.models import API_VERSION_V2, API_VERSION_V2_LEGACY, StackSpec

    legacy = {**stack_doc, "apiVersion": API_VERSION_V2_LEGACY}
    stack, notes = parse_stack(legacy)
    assert stack.apiVersion == API_VERSION_V2
    assert notes == [f"apiVersion renamed from {API_VERSION_V2_LEGACY} to {API_VERSION_V2}"]
    assert stack == parse_stack(stack_doc)[0]
    # Stored drafts validated directly (no migration step) also load.
    assert StackSpec.model_validate(legacy).apiVersion == API_VERSION_V2
