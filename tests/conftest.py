from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from evalmesh_core.ir.yaml_io import load_document
from evalmesh_core.registry.loader import Registry, load_builtin_registry

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


@pytest.fixture(scope="session")
def registry() -> Registry:
    return load_builtin_registry()


def _load(name: str) -> dict[str, Any]:
    return load_document((EXAMPLES / name).read_text(encoding="utf-8"))


@pytest.fixture
def stack_doc() -> dict[str, Any]:
    return copy.deepcopy(_load("stack.yaml"))


@pytest.fixture
def legacy_doc() -> dict[str, Any]:
    return copy.deepcopy(_load("stack-v1-legacy.yaml"))
