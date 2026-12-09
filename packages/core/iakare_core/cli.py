"""`iakare` command line. Exit codes: 0 pass, 1 blocked (validate) or gate failed (eval, gate), 2 invalid input, error or
insufficient evidence."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from iakare_core.deploy_cli import add_commands as add_deploy_commands
from iakare_core.eval_cli import ApiError, add_commands
from iakare_core.harness.validate import validate_document
from iakare_core.ir.canonical import semantic_hash
from iakare_core.ir.yaml_io import DocumentError, dump_json, dump_yaml, load_document
from iakare_core.registry.loader import load_builtin_registry


def _load(path: str) -> dict[str, object]:
    return load_document(Path(path).read_text(encoding="utf-8"))


def cmd_validate(args: argparse.Namespace) -> int:
    registry = load_builtin_registry()
    stack, report = validate_document(_load(args.file), registry)
    if args.format == "json":
        print(report.model_dump_json(indent=2))
    else:
        print(f"status: {report.status}  hash: {report.semanticHash}")
        print(f"blockers: {report.counts['blocker']}  warnings: {report.counts['warning']}  info: {report.counts['info']}")
        for d in report.diagnostics:
            print(f"  [{d.severity.value:7}] {d.ruleId}: {d.message}")
        for note in report.notes:
            print(f"  note: {note}")
    if stack is None:
        return 2
    return 1 if report.status == "blocked" else 0


def cmd_hash(args: argparse.Namespace) -> int:
    registry = load_builtin_registry()
    stack, _ = validate_document(_load(args.file), registry)
    if stack is None:
        print("invalid document", file=sys.stderr)
        return 2
    print(semantic_hash(stack))
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    registry = load_builtin_registry()
    stack, _ = validate_document(_load(args.file), registry)
    if stack is None:
        print("invalid document", file=sys.stderr)
        return 2
    data = stack.model_dump(mode="json")
    print(dump_json(data) if args.format == "json" else dump_yaml(data), end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="iakare", description="Iakare Forge architecture tooling")
    sub = parser.add_subparsers(dest="command", required=True)
    v = sub.add_parser("validate", help="Structural validation of a StackSpec")
    v.add_argument("file")
    v.add_argument("--format", choices=["text", "json"], default="text")
    v.set_defaults(func=cmd_validate)
    h = sub.add_parser("hash", help="Print the semantic hash")
    h.add_argument("file")
    h.set_defaults(func=cmd_hash)
    m = sub.add_parser("migrate", help="Upgrade a document to the current apiVersion")
    m.add_argument("file")
    m.add_argument("--format", choices=["yaml", "json"], default="yaml")
    m.set_defaults(func=cmd_migrate)
    add_commands(sub)
    add_deploy_commands(sub)
    args = parser.parse_args(argv)
    try:
        code: int = args.func(args)
    except (DocumentError, OSError, ApiError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
