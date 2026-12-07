"""Runtime dependencies held on app.state.runtime. Tests replace the provider factory and the vector index."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request

from iakare_api.config import Settings
from iakare_runtime.factory import SecretLookup, provider_for
from iakare_runtime.netguard import DEFAULT_ALLOWED_PORTS
from iakare_runtime.providers.base import Provider
from iakare_runtime.secrets import SecretBackendUnavailable, SecretCipher
from iakare_runtime.vector import QdrantIndex

ProviderFactory = Callable[[str, dict[str, Any], dict[str, str], SecretLookup], Provider]


@dataclass
class RuntimeDeps:
    settings: Settings
    cipher: SecretCipher | None
    cipher_error: str | None
    provider_factory: ProviderFactory
    index_factory: Callable[[], QdrantIndex]
    _index: QdrantIndex | None = field(default=None, repr=False)

    @property
    def index(self) -> QdrantIndex:
        if self._index is None:
            self._index = self.index_factory()
        return self._index

    async def close(self) -> None:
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

    # The local model server the operator configured is trusted by port too (the SSRF guard still checks the address).
    ports = DEFAULT_ALLOWED_PORTS
    if settings.local_model_url:
        local = urlsplit(settings.local_model_url)
        with contextlib.suppress(ValueError):
            ports = ports | {local.port or (443 if local.scheme == "https" else 80)}

    def providers(kind: str, config: dict[str, Any], refs: dict[str, str], secrets: SecretLookup) -> Provider:
        return provider_for(kind, config, refs, secrets, allow_private_endpoints=settings.allow_private_endpoints, allowed_ports=ports)

    def index() -> QdrantIndex:
        key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        return QdrantIndex(settings.qdrant_url, key)

    return RuntimeDeps(settings, cipher, error, providers, index)


def get_runtime(request: Request) -> RuntimeDeps:
    deps: RuntimeDeps = request.app.state.runtime
    return deps
