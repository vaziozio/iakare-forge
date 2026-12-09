"""Typed runtime failures. Messages are sanitized: never secrets, prompts or document text."""

from __future__ import annotations

import re
from typing import Any

from iakare_core.plugins.contracts import AdapterError, ErrorCode

RETRYABLE = frozenset({ErrorCode.rate_limited, ErrorCode.unavailable, ErrorCode.timeout})
MAX_PROVIDER_MESSAGE = 300
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
_FIELD_PATH = re.compile(r"^[A-Za-z_][\w.\[\]-]{0,120}$")
_TOKEN = re.compile(r"[A-Za-z0-9_\-]{24,}|\b(?:sk|pk|rk)-[\w-]{4,}|\bAIza[\w-]{8,}|\bBearer\s+\S+", re.IGNORECASE)
_CODE = re.compile(r"^[A-Za-z_][\w.-]{0,60}$")


def sanitize_provider_message(text: object, secrets: tuple[str, ...] = ()) -> str | None:
    """A provider's error message, kept for diagnosis but stripped of what could be payload or a credential: quoted
    values are dropped unless they look like a field path ('contents[3].parts[0]'), long token-like strings are
    removed, personal data patterns are redacted, whitespace is collapsed and the result is cut to 300 characters."""
    if not isinstance(text, str) or not text.strip():
        return None
    from iakare_runtime.guardrails import redact_pii  # local import: guardrails does not depend on errors

    def quoted(m: re.Match[str]) -> str:
        inner = m.group(0)[1:-1]
        path_like = _FIELD_PATH.match(inner) and ("." in inner or "[" in inner)  # a bare word may be a name
        return m.group(0) if path_like else "[value removed]"

    out = text
    for secret in secrets:
        if secret:
            out = out.replace(secret, "[key removed]")
    out = _QUOTED.sub(quoted, out)
    out = _TOKEN.sub("[token removed]", out)
    out, _ = redact_pii(out)
    out = " ".join(out.split())
    return out if len(out) <= MAX_PROVIDER_MESSAGE else out[: MAX_PROVIDER_MESSAGE - 1] + "…"


def provider_code(value: object) -> str | None:
    """A provider's machine-readable error code or type (e.g. INVALID_ARGUMENT, invalid_request_error), if it looks
    like one."""
    return value if isinstance(value, str) and _CODE.match(value) else None


class RuntimeFailure(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool | None = None,
        provider_request_id: str | None = None,
        provider_status: int | None = None,
        provider_code: str | None = None,
        provider_message: str | None = None,
        agent_deadline: bool = False,
    ) -> None:
        super().__init__(message)
        # The agent's own deadline (`deadlineMs`) ended the run, not a provider or a tool (BACKLOG M4-11).
        self.agent_deadline = agent_deadline
        self.code = code
        self.message = message
        self.retryable = code in RETRYABLE if retryable is None else retryable
        self.provider_request_id = provider_request_id
        self.provider_status = provider_status
        self.provider_code = provider_code
        self.provider_message = provider_message  # already sanitized (sanitize_provider_message)

    def diagnostics(self) -> dict[str, Any]:
        """What a span and a log line may keep about this failure: no prompt, argument, result or credential."""
        out: dict[str, Any] = {"errorCode": self.code.value}
        if self.agent_deadline:
            out["agentDeadline"] = True
        for key, value in (
            ("providerStatus", self.provider_status),
            ("providerCode", self.provider_code),
            ("providerMessage", self.provider_message),
            ("providerRequestId", self.provider_request_id),
        ):
            if value is not None:
                out[key] = value
        return out

    def to_error(self) -> AdapterError:
        return AdapterError(code=self.code, message=self.message, retryable=self.retryable, provider_request_id=self.provider_request_id)

    def __repr__(self) -> str:
        return f"RuntimeFailure({self.code.value!r}, {self.message!r})"


def from_http_status(
    status: int,
    provider: str,
    request_id: str | None = None,
    *,
    code: object = None,
    message: object = None,
    secrets: tuple[str, ...] = (),
) -> RuntimeFailure:
    """Map a provider HTTP status to the shared error contract (spec 08: 401/403/429/5xx), keeping the provider's own
    error code and a sanitized message for diagnosis."""
    failure = _from_status(status, provider, request_id)
    failure.provider_status = status
    failure.provider_code = provider_code(code)
    failure.provider_message = sanitize_provider_message(message, secrets)
    return failure


def _from_status(status: int, provider: str, request_id: str | None) -> RuntimeFailure:
    if status == 401:
        return RuntimeFailure(ErrorCode.unauthenticated, f"{provider}: credential rejected (401)", provider_request_id=request_id)
    if status == 403:
        return RuntimeFailure(ErrorCode.forbidden, f"{provider}: permission denied (403)", provider_request_id=request_id)
    if status == 404:
        return RuntimeFailure(ErrorCode.not_found, f"{provider}: model or resource not found (404)", provider_request_id=request_id)
    if status == 429:
        return RuntimeFailure(ErrorCode.rate_limited, f"{provider}: rate limited or quota exhausted (429)", provider_request_id=request_id)
    if status in (408, 504):
        return RuntimeFailure(ErrorCode.timeout, f"{provider}: upstream timeout ({status})", provider_request_id=request_id)
    if status >= 500:
        return RuntimeFailure(ErrorCode.unavailable, f"{provider}: provider unavailable ({status})", provider_request_id=request_id)
    if status in (400, 413, 422):
        return RuntimeFailure(ErrorCode.invalid_input, f"{provider}: request rejected ({status})", provider_request_id=request_id)
    return RuntimeFailure(ErrorCode.internal, f"{provider}: unexpected status {status}", provider_request_id=request_id)
