"""Architecture Harness: deterministic structural validation (spec 05)."""

from typing import Any

from iakare_core.harness.diagnostics import Diagnostic, Severity, ValidationReport

__all__ = ["Diagnostic", "Severity", "ValidationReport", "validate_stack"]


def __getattr__(name: str) -> Any:
    # Lazy: harness.validate imports composition, which imports harness.diagnostics (avoid an import cycle).
    if name == "validate_stack":
        from iakare_core.harness.validate import validate_stack

        return validate_stack
    raise AttributeError(name)
