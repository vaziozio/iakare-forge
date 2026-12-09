from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from iakare_api.config import Settings
from iakare_core.registry.loader import Registry


def get_session(request: Request) -> Iterator[Session]:
    yield from request.app.state.db.session(request.app.state.settings.tenant_id)  # ADR-0032: per request in A2


def get_registry(request: Request) -> Registry:
    registry: Registry = request.app.state.registry
    return registry


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings
