"""Runtime dependencies held on app.state.runtime. Tests replace the provider factory and the vector index."""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import Request

from iakare_api.config import Settings
from iakare_api.runtime.telemetry import RunTraces, TraceSinks
from iakare_runtime.factory import SecretLookup, parser_for, provider_for, reranker_for, toolkit_for
from iakare_runtime.ingest.remote import HttpParser
from iakare_runtime.netguard import DEFAULT_ALLOWED_PORTS
from iakare_runtime.planner import PlannerGate
from iakare_runtime.providers.base import Provider
from iakare_runtime.rerank import TeiReranker
from iakare_runtime.secrets import SecretBackendUnavailable, SecretCipher
from iakare_runtime.tools.mcp_toolkit import McpToolkit
from iakare_runtime.vector import QdrantIndex

if TYPE_CHECKING:
    from iakare_api.runtime.scoring import OnlineScorer

ProviderFactory = Callable[[str, dict[str, Any], dict[str, str], SecretLookup], Provider]
ToolkitFactory = Callable[[str, dict[str, Any], dict[str, str], SecretLookup], McpToolkit]
ParserFactory = Callable[[dict[str, Any], dict[str, str], SecretLookup], HttpParser]
RerankerFactory = Callable[[dict[str, Any], dict[str, str], SecretLookup], TeiReranker]


@dataclass
class RuntimeDeps:
    settings: Settings
    cipher: SecretCipher | None
    cipher_error: str | None
    provider_factory: ProviderFactory
    index_factory: Callable[[], QdrantIndex]
    toolkit_factory: ToolkitFactory
    parser_factory: ParserFactory
    reranker_factory: RerankerFactory
    planner_gate: PlannerGate = field(default_factory=PlannerGate, repr=False)
    traces: RunTraces | TraceSinks | None = field(default=None, repr=False)  # OTLP export of finished runs (ADR-0019, 0040)
    session_key: bytes | None = field(default=None, repr=False)  # HMAC key of exported session pseudonyms (ADR-0040)
    online: OnlineScorer | None = field(default=None, repr=False)  # judged online scores (ADR-0021), set at startup
    _index: QdrantIndex | None = field(default=None, repr=False)

    @property
    def index(self) -> QdrantIndex:
        if self._index is None:
            self._index = self.index_factory()
        return self._index

    async def close(self) -> None:
        if self.traces is not None:
            self.traces.shutdown()  # flushes what is still queued
            self.traces = None
        if self._index is not None:
            await self._index.close()
            self._index = None


def build_runtime(settings: Settings) -> RuntimeDeps:
    cipher: SecretCipher | None = None
    error: str | None = None
    try:
        raw = settings.secrets_master_key.get_secret_value() if settings.secrets_master_key else None
        cipher = SecretCipher.from_setting(raw)
    except SecretBackendUnavailable as exc:
        error = str(exc)

    # Servers the operator configured (local models, demo MCP) are trusted by port too; the SSRF guard still checks
    # every address.
    ports = DEFAULT_ALLOWED_PORTS
    for configured in (settings.local_model_url, settings.demo_mcp_url):
        if configured:
            parts = urlsplit(configured)
            with contextlib.suppress(ValueError):
                ports = ports | {parts.port or (443 if parts.scheme == "https" else 80)}
    ports = ports | extra_ports(settings.extra_endpoint_ports)

    def providers(kind: str, config: dict[str, Any], refs: dict[str, str], secrets: SecretLookup) -> Provider:
        return provider_for(kind, config, refs, secrets, allow_private_endpoints=settings.allow_private_endpoints, allowed_ports=ports)

    def index() -> QdrantIndex:
        key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        return QdrantIndex(settings.qdrant_url, key)

    def toolkits(qid: str, config: dict[str, Any], refs: dict[str, str], secrets: SecretLookup) -> McpToolkit:
        return toolkit_for(qid, config, refs, secrets, allow_private_endpoints=settings.allow_private_endpoints, allowed_ports=ports)

    def parsers(config: dict[str, Any], refs: dict[str, str], secrets: SecretLookup) -> HttpParser:
        return parser_for(config, refs, secrets, allow_private_endpoints=settings.allow_private_endpoints, allowed_ports=ports)

    def rerankers(config: dict[str, Any], refs: dict[str, str], secrets: SecretLookup) -> TeiReranker:
        return reranker_for(config, refs, secrets, allow_private_endpoints=settings.allow_private_endpoints, allowed_ports=ports)

    gate = PlannerGate(
        ttl_s=settings.planner_cache_ttl_seconds,
        max_entries=settings.planner_cache_entries,
        calls_per_minute=settings.planner_calls_per_minute,
        daily_tokens=settings.planner_daily_tokens,
    )
    sinks: list[RunTraces] = []
    if settings.otel_endpoint:
        headers = settings.otel_headers.get_secret_value() if settings.otel_headers else None
        sinks.append(RunTraces.otlp(settings.otel_endpoint, headers, settings.otel_service_name))
    if settings.langfuse_url and settings.langfuse_public_key and settings.langfuse_secret_key:
        secret = settings.langfuse_secret_key.get_secret_value()
        sinks.append(RunTraces.langfuse_otlp(settings.langfuse_url, settings.langfuse_public_key, secret, settings.otel_service_name))
    traces: RunTraces | TraceSinks | None = sinks[0] if len(sinks) == 1 else TraceSinks(sinks) if sinks else None
    session_key = None
    if settings.secrets_master_key:  # derived, never the master key itself; no key: no session id is exported
        master = settings.secrets_master_key.get_secret_value().split(",")[0].strip()
        session_key = hashlib.sha256(f"iakare-langfuse-session:{master}".encode()).digest()
    return RuntimeDeps(
        settings, cipher, error, providers, index, toolkits, parsers, rerankers, gate, traces=traces, session_key=session_key
    )


def get_runtime(request: Request) -> RuntimeDeps:
    deps: RuntimeDeps = request.app.state.runtime
    return deps


MAX_PORT_RANGE = 100


def extra_ports(text: str) -> frozenset[int]:
    """Operator-allowed extra ports ("8091, 3000, 8100-8119"); anything else is ignored, a range wider than
    MAX_PORT_RANGE included: the setting opens named ports, not the whole machine."""
    out: set[int] = set()
    for part in text.split(","):
        first, dash, last = (p.strip() for p in part.partition("-"))
        last = last if dash else first
        if not (first.isdecimal() and last.isdecimal()):
            continue
        low, high = int(first), int(last)
        if 0 < low <= high < 65536 and high - low < MAX_PORT_RANGE:
            out.update(range(low, high + 1))
    return frozenset(out)
