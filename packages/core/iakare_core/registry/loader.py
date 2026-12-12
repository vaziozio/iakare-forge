"""Component Registry: loads reviewed built-in manifests and templates shipped with the package."""

from __future__ import annotations

import json
from collections.abc import Iterable
from functools import lru_cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from iakare_core.ir.models import SubgraphInstance, parse_component_ref
from iakare_core.registry.models import ComponentManifest, ComponentStatus, SubgraphTemplate

REGISTRY_VERSION = "2026.12.0"

# Component refs with a runtime adapter in iakare_runtime and passing contract tests (ADR-0005, ADR-0009).
# tests/runtime/test_registry_adapters.py keeps this list and the runtime in sync.
REGISTERED_ADAPTERS: frozenset[str] = frozenset(
    f"{c}@0.1.0"
    for c in (
        "runtime.http",
        "runtime.response",
        "agent.bounded",
        "memory.session",
        "memory.longterm",
        "model.gemini",
        "model.openai",
        "model.anthropic",
        "model.openai-compatible",
        "embedding.provider",
        "vector.qdrant",
        "retrieval.dense",
        "retrieval.hybrid",
        "reranker.tei",
        "source.upload",
        "parser.pdf-text",
        "parser.http",
        "chunker.recursive",
        "ingestion.indexer",
        "toolkit.mcp-http",
        "security.input",
        "security.output",
        "evaluator.bundle",
    )
) | {"chunker.recursive@0.2.0"}  # keeps a Markdown heading with its text (ADR-0033 amendment)


class RegistryError(ValueError):
    pass


def _version_key(version: str) -> tuple[int, ...]:
    core = version.split("-", 1)[0]
    return tuple(int(p) for p in core.split("."))


class Registry:
    def __init__(self, manifests: Iterable[ComponentManifest], templates: Iterable[SubgraphTemplate] = ()) -> None:
        self._components: dict[str, ComponentManifest] = {}
        for manifest in manifests:
            if manifest.ref in self._components:
                raise RegistryError(f"duplicate manifest {manifest.ref}")
            try:
                Draft202012Validator.check_schema(manifest.configSchema)
                Draft202012Validator.check_schema(manifest.credentialSchema)
            except SchemaError as exc:
                raise RegistryError(f"{manifest.ref}: invalid schema: {exc.message}") from exc
            if manifest.executable and manifest.ref not in REGISTERED_ADAPTERS:
                raise RegistryError(f"{manifest.ref}: executable without a registered, tested adapter")
            self._components[manifest.ref] = manifest
        self._templates: dict[str, SubgraphTemplate] = {}
        for template in templates:
            if template.ref in self._templates:
                raise RegistryError(f"duplicate template {template.ref}")
            self._templates[template.ref] = template

    @property
    def version(self) -> str:
        return REGISTRY_VERSION

    def components(self) -> list[ComponentManifest]:
        return sorted(self._components.values(), key=lambda m: (m.category.value, m.id, _version_key(m.version)))

    def templates(self) -> list[SubgraphTemplate]:
        return sorted(self._templates.values(), key=lambda t: t.id)

    def get(self, ref: str) -> ComponentManifest | None:
        return self._components.get(ref)

    def get_version(self, component_id: str, version: str) -> ComponentManifest | None:
        return self._components.get(f"{component_id}@{version}")

    def has_name(self, component_id: str) -> bool:
        return any(m.id == component_id for m in self._components.values())

    def resolve(self, ref: str) -> ComponentManifest | None:
        try:
            parse_component_ref(ref)
        except ValueError:
            return None
        return self.get(ref)

    def get_template(self, ref: str) -> SubgraphTemplate | None:
        return self._templates.get(ref)

    def instantiate_template(self, ref: str, instance_id: str, parameters: dict[str, Any] | None = None) -> SubgraphInstance:
        template = self.get_template(ref)
        if template is None:
            raise RegistryError(f"unknown template {ref}")
        params = {p.id: p.default for p in template.parameters}
        unknown = set(parameters or {}) - set(params)
        if unknown:
            raise RegistryError(f"unknown template parameters: {sorted(unknown)}")
        params.update(parameters or {})
        body = dict(template.body)
        body.update({"id": instance_id, "templateRef": template.ref, "parameters": params})
        body.setdefault("label", template.displayName)
        return SubgraphInstance.model_validate(body)

    def summary(self) -> dict[str, int]:
        counts = {s.value: 0 for s in ComponentStatus}
        for m in self._components.values():
            counts[m.status.value] += 1
        return counts


def _read_json_dir(folder: str) -> list[dict[str, Any]]:
    base = resources.files("iakare_core.registry").joinpath(folder)
    out: list[dict[str, Any]] = []
    for entry in sorted(base.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".json"):
            out.append(json.loads(entry.read_text(encoding="utf-8")))
    return out


@lru_cache(maxsize=1)
def load_builtin_registry() -> Registry:
    manifests = [ComponentManifest.model_validate(d) for d in _read_json_dir("manifests")]
    templates = [SubgraphTemplate.model_validate(d) for d in _read_json_dir("templates")]
    return Registry(manifests, templates)
