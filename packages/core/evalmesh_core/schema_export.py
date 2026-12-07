"""Generate JSON Schemas for the public contracts into packages/schemas (checked by CI)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from evalmesh_core.harness.diagnostics import ValidationReport
from evalmesh_core.ir.models import StackSpec
from evalmesh_core.registry.models import ComponentManifest, SubgraphTemplate

SCHEMAS: dict[str, Any] = {
    "stackspec.v2alpha1.schema.json": StackSpec,
    "component-manifest.schema.json": ComponentManifest,
    "subgraph-template.schema.json": SubgraphTemplate,
    "validation-report.schema.json": ValidationReport,
}


def render() -> dict[str, str]:
    out: dict[str, str] = {}
    for filename, model in SCHEMAS.items():
        schema = model.model_json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://evalmesh.dev/schemas/{filename}"
        out[filename] = json.dumps(schema, indent=2, sort_keys=True) + "\n"
    return out


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    target = Path(args[0]) if args else Path("packages/schemas")
    target.mkdir(parents=True, exist_ok=True)
    for name, text in render().items():
        (target / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(SCHEMAS)} schemas to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
