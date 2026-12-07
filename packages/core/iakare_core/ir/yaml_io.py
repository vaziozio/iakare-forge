"""Safe YAML/JSON parsing for imported documents (spec 08: imported YAML is untrusted)."""

from __future__ import annotations

import json
from typing import Any

import yaml
from yaml.nodes import Node as YamlNode

MAX_DOCUMENT_BYTES = 1_000_000
MAX_DEPTH = 32


class DocumentError(ValueError):
    """Raised when an imported document is malformed or unsafe."""


class _NoAliasSafeLoader(yaml.SafeLoader):
    """SafeLoader that rejects anchors/aliases (prevents billion-laughs expansion) and duplicate keys."""

    def compose_node(self, parent: YamlNode | None, index: Any) -> YamlNode | None:
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()  # type: ignore[no-untyped-call]
            raise DocumentError(f"YAML aliases are not allowed (line {event.start_mark.line + 1})")
        node = super().compose_node(parent, index)
        if node is not None and getattr(node, "anchor", None):
            raise DocumentError("YAML anchors are not allowed")
        return node

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise DocumentError(f"duplicate key {key!r} (line {key_node.start_mark.line + 1})")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _check_depth(obj: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise DocumentError(f"document nesting exceeds {MAX_DEPTH} levels")
    if isinstance(obj, dict):
        for value in obj.values():
            _check_depth(value, depth + 1)
    elif isinstance(obj, list):
        for value in obj:
            _check_depth(value, depth + 1)


def load_document(text: str, fmt: str = "auto") -> dict[str, Any]:
    """Parse YAML or JSON text into a mapping. Rejects unsafe tags, aliases and oversized input."""
    if len(text.encode("utf-8")) > MAX_DOCUMENT_BYTES:
        raise DocumentError(f"document exceeds {MAX_DOCUMENT_BYTES} bytes")
    stripped = text.lstrip()
    if fmt == "json" or (fmt == "auto" and stripped.startswith("{")):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise DocumentError(f"invalid JSON: {exc.msg} (line {exc.lineno})") from exc
    else:
        try:
            data = yaml.load(text, Loader=_NoAliasSafeLoader)  # noqa: S506 - custom SafeLoader subclass
        except DocumentError:
            raise
        except yaml.YAMLError as exc:
            raise DocumentError(f"invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise DocumentError("document root must be a mapping")
    _check_depth(data)
    return data


def dump_yaml(data: dict[str, Any]) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)


def dump_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
