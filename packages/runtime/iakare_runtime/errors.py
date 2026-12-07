"""Typed runtime failures. Messages are sanitized: never secrets, prompts or document text."""

from __future__ import annotations

from iakare_core.plugins.contracts import AdapterError, ErrorCode

RETRYABLE = frozenset({ErrorCode.rate_limited, ErrorCode.unavailable, ErrorCode.timeout})


class RuntimeFailure(Exception):
    def __init__(self, code: ErrorCode, message: str, *, retryable: bool | None = None, provider_request_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = code in RETRYABLE if retryable is None else retryable
        self.provider_request_id = provider_request_id

    def to_error(self) -> AdapterError:
        return AdapterError(code=self.code, message=self.message, retryable=self.retryable, provider_request_id=self.provider_request_id)

    def __repr__(self) -> str:
        return f"RuntimeFailure({self.code.value!r}, {self.message!r})"


def from_http_status(status: int, provider: str, request_id: str | None = None) -> RuntimeFailure:
    """Map a provider HTTP status to the shared error contract (spec 08: 401/403/429/5xx)."""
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
