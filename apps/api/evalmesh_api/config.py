from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVALMESH_", env_file=None)

    database_url: str = "sqlite:///./.data/evalmesh.db"
    environment: str = "development"
    # Local mode has no authentication (KNOWN_ISSUES): bind to localhost only.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    log_level: str = "INFO"
    max_request_bytes: int = 2_000_000
    tenant_id: str = "local"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
