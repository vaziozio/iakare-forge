from __future__ import annotations

from fastapi import Request

from iakare_api.auth import get_session
from iakare_api.config import Settings
from iakare_core.registry.loader import Registry

__all__ = ["get_registry", "get_session", "get_settings_dep"]


def get_registry(request: Request) -> Registry:
    registry: Registry = request.app.state.registry
    return registry


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings
