from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IAKARE_", env_file=None)

    database_url: str = "sqlite:///./.data/iakare.db"
    environment: str = "development"
    # Local mode has no authentication (KNOWN_ISSUES): bind to localhost only.
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    log_level: str = "INFO"
    max_request_bytes: int = 2_000_000
    tenant_id: str = "local"
    # M2 runtime (ADR-0009/0010/0011)
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    secrets_master_key: SecretStr | None = None  # Fernet key(s), comma-separated; never stored in the database
    allow_private_endpoints: bool = True  # self-hosted: private model endpoints allowed; metadata/link-local always blocked
    max_upload_bytes: int = 20_000_000
    worker_enabled: bool = True
    worker_poll_seconds: float = 1.0
    job_lease_seconds: int = 600


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
