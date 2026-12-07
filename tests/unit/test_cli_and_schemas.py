from __future__ import annotations

from pathlib import Path

from evalmesh_core.cli import main
from evalmesh_core.schema_export import render

ROOT = Path(__file__).resolve().parents[2]


def test_cli_validate_example(capsys):
    assert main(["validate", str(ROOT / "examples/stack.yaml")]) == 0
    assert "passed_with_warnings" in capsys.readouterr().out


def test_cli_blocked_exit_1(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("apiVersion: evalmesh.io/v2alpha1\nkind: StackSpec\nmetadata: {name: x}\nnodes:\n- {id: a, componentRef: nope.x@0.1.0}\n")
    assert main(["validate", str(p)]) == 1


def test_cli_invalid_exit_2(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("a: !!python/name:os.system\n")
    assert main(["validate", str(p)]) == 2


def test_cli_hash_and_migrate(capsys):
    assert main(["hash", str(ROOT / "examples/stack.yaml")]) == 0
    assert capsys.readouterr().out.startswith("sha256:")
    assert main(["migrate", str(ROOT / "examples/stack-v1-legacy.yaml")]) == 0
    assert "evalmesh.io/v2alpha1" in capsys.readouterr().out


def test_generated_schemas_up_to_date():
    for name, text in render().items():
        path = ROOT / "packages/schemas" / name
        assert path.read_text(encoding="utf-8") == text, f"{name} is stale: run python -m evalmesh_core.schema_export"
