"""Preflight of a production installation (ADR-0053): it names settings, never their values."""

from __future__ import annotations

from typing import Any

import pytest
from cryptography.fernet import Fernet

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.preflight import check, errors

KEY = Fernet.generate_key().decode()
GOOD: dict[str, Any] = {
    "environment": "production",
    "auth_mode": "oidc",
    "oidc_issuer": "https://login.example.com/realms/iakare",
    "oidc_audience": "iakare-api",
    "database_url": "postgresql+psycopg://iakare_app:app-pass@db.internal:5432/iakare",
    "secrets_master_key": KEY,
    "cors_origins": ["https://forge.example.com"],
    "qdrant_url": "http://qdrant:6333",
    "oidc_client_id": "iakare-studio",
    "oidc_client_secret": "client-secret-value",
    "public_url": "https://forge.example.com",
}


def settings(**changes: Any) -> Settings:
    return Settings(**(GOOD | changes))


def flagged(s: Settings) -> set[tuple[str, str]]:
    return {(f.level, f.setting) for f in check(s)}


def test_a_complete_production_configuration_passes() -> None:
    assert check(settings()) == []


def test_development_is_not_checked_and_an_unknown_environment_is_an_error() -> None:
    assert check(Settings()) == []
    assert flagged(settings(environment="prodution")) == {("error", "IAKARE_ENVIRONMENT")}


@pytest.mark.parametrize(
    ("changes", "setting"),
    [
        ({"auth_mode": "local"}, "IAKARE_AUTH_MODE"),
        ({"oidc_issuer": "http://login.example.com"}, "IAKARE_OIDC_ISSUER"),
        ({"oidc_audience": None}, "IAKARE_OIDC_AUDIENCE"),
        ({"database_url": "sqlite:///x.db"}, "IAKARE_DATABASE_URL"),
        ({"secrets_master_key": None}, "IAKARE_SECRETS_MASTER_KEY"),
        ({"secrets_master_key": "not-a-fernet-key"}, "IAKARE_SECRETS_MASTER_KEY"),
        ({"cors_origins": ["https://forge.example.com", "http://localhost:5173"]}, "IAKARE_CORS_ORIGINS"),
        ({"cors_origins": ["https://127.0.0.1"]}, "IAKARE_CORS_ORIGINS"),
        ({"oidc_client_secret": None}, "IAKARE_OIDC_CLIENT_SECRET"),
        ({"public_url": "http://forge.example.com"}, "IAKARE_PUBLIC_URL"),
        ({"public_url": "https://localhost"}, "IAKARE_PUBLIC_URL"),
        ({"public_url": None}, "IAKARE_PUBLIC_URL"),
        (
            {
                "migration_database_url": "postgresql+psycopg://iakare:owner@db.internal/iakare",
                "database_url": "postgresql+psycopg://iakare:owner@db.internal/iakare",
            },
            "IAKARE_DATABASE_URL",
        ),
    ],
)
def test_an_unsafe_setting_is_an_error(changes: dict[str, Any], setting: str) -> None:
    assert ("error", setting) in flagged(settings(**changes))


def test_warnings_do_not_stop_the_installation() -> None:
    s = settings(
        migration_database_url="postgresql+psycopg://iakare:owner@db.internal/iakare",
        qdrant_url="https://vectors.example.com",
        log_level="DEBUG",
        demo_mcp_url="http://mcp-demo:8090/mcp",
        oidc_client_id=None,
    )
    assert {f.level for f in check(s)} == {"warning"}
    assert flagged(s) == {
        ("warning", "IAKARE_MIGRATION_DATABASE_URL"),
        ("warning", "IAKARE_QDRANT_API_KEY"),
        ("warning", "IAKARE_LOG_LEVEL"),
        ("warning", "IAKARE_DEMO_MCP_URL"),
        ("warning", "IAKARE_OIDC_CLIENT_ID"),
    }


def test_findings_never_carry_a_value() -> None:
    s = settings(secrets_master_key="not-a-fernet-key", database_url="sqlite:///secret-path.db", cors_origins=["http://leak.example"])
    text = repr(check(s))
    for value in ("not-a-fernet-key", "secret-path", "leak.example", "app-pass", "client-secret-value"):
        assert value not in text


def test_the_api_refuses_to_start_on_an_error() -> None:
    with pytest.raises(RuntimeError, match="IAKARE_AUTH_MODE"):
        create_app(settings(auth_mode="local"))
    assert errors(check(settings())) == []
