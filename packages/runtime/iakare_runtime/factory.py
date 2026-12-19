"""Build providers from IR node config + resolved credentials. The only place secrets are dereferenced."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import httpx

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.ingest.remote import HttpParser, parser_settings
from iakare_runtime.netguard import DEFAULT_ALLOWED_PORTS, check_endpoint
from iakare_runtime.pinning import guarded_transport, guarded_transport2
from iakare_runtime.providers.base import Provider
from iakare_runtime.providers.gemini import GeminiProvider
from iakare_runtime.providers.http_providers import OPENAI_BASE, AnthropicProvider, OpenAIProvider
from iakare_runtime.rerank import DEFAULT_MAX_PASSAGE_CHARS, DEFAULT_TIMEOUT_MS, TeiReranker
from iakare_runtime.tools.mcp_toolkit import McpToolkit

SecretLookup = Callable[[str], str]  # secret:// ref -> value; raises RuntimeFailure(unauthenticated) when missing


def component_id(ref: str) -> str:
    return ref.split("@", 1)[0]


def _credential(credential_refs: dict[str, str], secrets: SecretLookup, *, required: bool) -> str | None:
    ref = credential_refs.get("api")
    if not ref:
        if required:
            raise RuntimeFailure(ErrorCode.unauthenticated, "credential reference 'api' is not set on this component")
        return None
    return secrets(ref)


def provider_for(
    kind: str,
    config: dict[str, Any],
    credential_refs: dict[str, str],
    secrets: SecretLookup,
    *,
    allow_private_endpoints: bool,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
) -> Provider:
    """kind: gemini | openai | anthropic | openai-compatible."""
    if kind == "gemini":
        return GeminiProvider(_credential(credential_refs, secrets, required=True) or "")
    if kind == "openai":
        return OpenAIProvider(OPENAI_BASE, _credential(credential_refs, secrets, required=True), compatible=False)
    if kind == "anthropic":
        return AnthropicProvider(_credential(credential_refs, secrets, required=True) or "")
    if kind == "openai-compatible":
        base = config.get("baseUrl")
        if not base:
            raise RuntimeFailure(ErrorCode.invalid_input, "baseUrl is required for an OpenAI-compatible endpoint")
        url = check_endpoint(str(base), allow_private=allow_private_endpoints, allowed_ports=allowed_ports)
        connect = partial(guarded_transport, url, allow_private=allow_private_endpoints, allowed_ports=allowed_ports)
        return OpenAIProvider(url, _credential(credential_refs, secrets, required=False), compatible=True, connect=connect)
    raise RuntimeFailure(ErrorCode.unsupported, f"no provider adapter for {kind!r}")


def toolkit_for(
    qid: str,
    config: dict[str, Any],
    credential_refs: dict[str, str],
    secrets: SecretLookup,
    *,
    allow_private_endpoints: bool,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
) -> McpToolkit:
    """An MCP toolkit (not yet connected). The endpoint passes the SSRF guard; the bearer token, when a reference is
    set, is resolved here and only ever sent as an HTTP header (never to a model)."""
    base = config.get("baseUrl")
    if not base:
        raise RuntimeFailure(ErrorCode.invalid_input, f"{qid}: baseUrl is required for an MCP toolkit")
    url = check_endpoint(str(base), allow_private=allow_private_endpoints, allowed_ports=allowed_ports)
    connect = partial(guarded_transport2, url, allow_private=allow_private_endpoints, allowed_ports=allowed_ports)
    return McpToolkit(qid, url, config, bearer=_credential(credential_refs, secrets, required=False), connect=connect)


def parser_for(
    config: dict[str, Any],
    credential_refs: dict[str, str],
    secrets: SecretLookup,
    *,
    allow_private_endpoints: bool,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HttpParser:
    """A parser service (ADR-0033). The endpoint passes the SSRF guard here and again before every request."""
    base = config.get("baseUrl")
    if not base:
        raise RuntimeFailure(ErrorCode.invalid_input, "baseUrl is required for a parser service")
    url = check_endpoint(str(base), allow_private=allow_private_endpoints, allowed_ports=allowed_ports)
    return HttpParser(
        url,
        token=_credential(credential_refs, secrets, required=False),
        allow_private_endpoints=allow_private_endpoints,
        allowed_ports=allowed_ports,
        transport=transport,
        **parser_settings(config),
    )


def reranker_for(
    config: dict[str, Any],
    credential_refs: dict[str, str],
    secrets: SecretLookup,
    *,
    allow_private_endpoints: bool,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
    transport: httpx.AsyncBaseTransport | None = None,
) -> TeiReranker:
    """A TEI reranking service (ADR-0038). The endpoint passes the SSRF guard here and again before every request."""
    base = config.get("baseUrl")
    if not base:
        raise RuntimeFailure(ErrorCode.invalid_input, "baseUrl is required for a reranker")
    url = check_endpoint(str(base), allow_private=allow_private_endpoints, allowed_ports=allowed_ports)
    return TeiReranker(
        url,
        token=_credential(credential_refs, secrets, required=False),
        timeout_ms=int(config.get("timeoutMs") or DEFAULT_TIMEOUT_MS),
        max_passage_chars=int(config.get("maxPassageChars") or DEFAULT_MAX_PASSAGE_CHARS),
        allow_private_endpoints=allow_private_endpoints,
        allowed_ports=allowed_ports,
        transport=transport,
    )


MODEL_KINDS = {
    "model.gemini": "gemini",
    "model.openai": "openai",
    "model.anthropic": "anthropic",
    "model.openai-compatible": "openai-compatible",
}


def model_kind(ref: str) -> str:
    kind = MODEL_KINDS.get(component_id(ref))
    if not kind:
        raise RuntimeFailure(ErrorCode.unsupported, f"{ref} is not a model component")
    return kind


def embedding_kind(config: dict[str, Any]) -> str:
    kind = config.get("provider")
    if kind not in ("gemini", "openai", "openai-compatible"):
        raise RuntimeFailure(ErrorCode.invalid_input, "embedding provider is not set")
    return str(kind)


def embedding_fingerprint(config: dict[str, Any]) -> str:
    """Identity of the vector space: same provider + model + requested dimensions (spec 11)."""
    return f"{config.get('provider')}:{config.get('modelId')}:{config.get('dimensions') or 'native'}"
