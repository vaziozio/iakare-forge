"""Detection of inline secrets in IR documents. Values are never echoed back."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

SECRET_KEY_RE = re.compile(
    r"^(api[_-]?key|apikey|secret|client[_-]?secret|password|passwd|access[_-]?token|auth[_-]?token|"
    r"bearer[_-]?token|token|private[_-]?key|secret[_-]?key|signing[_-]?key)$",
    re.IGNORECASE,
)
SECRET_VALUE_RES = (
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),  # OpenAI/Anthropic style keys
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),  # Google API key
    re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),  # GitHub tokens
    re.compile(r"AKIA[0-9A-Z]{16}"),  # AWS access key id
    re.compile(r"xox[abposr]-[A-Za-z0-9-]{10,}"),  # Slack tokens
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
)
SECRET_REF_PREFIX = "secret://"  # noqa: S105 - reference scheme, not a secret


def looks_like_secret_value(value: str) -> bool:
    return any(p.search(value) for p in SECRET_VALUE_RES)


def find_inline_secrets(obj: Any, path: str = "") -> Iterator[str]:
    """Yield JSON-pointer-like paths of values that look like inline secrets."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            sub = f"{path}.{key}" if path else str(key)
            if (
                isinstance(key, str)
                and SECRET_KEY_RE.match(key)
                and isinstance(value, str)
                and value
                and not value.startswith(SECRET_REF_PREFIX)
            ):
                yield sub
            else:
                yield from find_inline_secrets(value, sub)
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            yield from find_inline_secrets(value, f"{path}[{i}]")
    elif isinstance(obj, str) and looks_like_secret_value(obj):
        yield path
