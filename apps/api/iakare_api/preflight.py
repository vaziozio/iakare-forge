"""Check an installation's settings before it serves anyone (ADR-0053).

    python -m iakare_api.preflight      prints the findings as JSON; exit 1 when one is an error

With `IAKARE_ENVIRONMENT=production` the API runs the same checks at startup and refuses to start on an error. Findings
name settings, never their values: no password, key or database URL is printed.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from typing import Literal
from urllib.parse import urlsplit

from iakare_api.config import Settings, get_settings
from iakare_runtime.secrets import SecretBackendUnavailable, SecretCipher

PRODUCTION = "production"
ENVIRONMENTS = ("development", PRODUCTION)
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


@dataclass(frozen=True)
class Finding:
    level: Literal["error", "warning"]
    setting: str
    message: str


def check(settings: Settings) -> list[Finding]:
    """Findings for a production installation. Other environments get only the environment check."""
    out: list[Finding] = []

    def error(setting: str, message: str) -> None:
        out.append(Finding("error", setting, message))

    def warning(setting: str, message: str) -> None:
        out.append(Finding("warning", setting, message))

    if settings.environment not in ENVIRONMENTS:
        error("IAKARE_ENVIRONMENT", f"must be one of {', '.join(ENVIRONMENTS)}")
        return out
    if settings.environment != PRODUCTION:
        return out

    # Who may call: a shared installation signs people in (ADR-0032); local mode has no login.
    if settings.auth_mode != "oidc":
        error("IAKARE_AUTH_MODE", "must be oidc: local mode has no login and trusts every client it accepts")
    if not (settings.oidc_issuer or "").startswith("https://"):
        error("IAKARE_OIDC_ISSUER", "must be the https URL of your identity provider's issuer")
    if not settings.oidc_audience:
        error("IAKARE_OIDC_AUDIENCE", "must name the audience your identity provider puts in access tokens")
    # Studio sign-in in the browser (ADR-0054): a confidential client with an https redirect URI on this site.
    if not settings.oidc_client_id:
        warning("IAKARE_OIDC_CLIENT_ID", "is empty: the studio cannot sign in; only tokens and application keys work")
    else:
        if not settings.oidc_client_secret or not settings.oidc_client_secret.get_secret_value().strip():
            error("IAKARE_OIDC_CLIENT_SECRET", "is required with IAKARE_OIDC_CLIENT_ID (the API is a confidential client)")
        public = urlsplit(settings.public_url or "")
        if public.scheme != "https" or (public.hostname or "") in LOOPBACK_HOSTS or public.path not in ("", "/"):
            error("IAKARE_PUBLIC_URL", "must be the studio's https origin (the redirect URI is <it>/auth/callback)")

    # Where data lives: PostgreSQL with row-level security, as an application role, not the owner.
    if not settings.database_url.startswith("postgresql"):
        error("IAKARE_DATABASE_URL", "must be PostgreSQL (row-level security); SQLite is for local mode")
    owner = _user_of(settings.migration_database_url)
    if owner is not None and urlsplit(settings.database_url).username == owner:
        error("IAKARE_DATABASE_URL", "connects as the owner that migrates; use the application role (IAKARE_DB_APP_ROLE)")
    if settings.migration_database_url or settings.db_app_password:
        warning(
            "IAKARE_MIGRATION_DATABASE_URL",
            "the API holds the database owner's credentials; give them only to the migrate job",
        )

    # Credentials at rest: without a master key nothing can be stored, so no model or tool can be called.
    if settings.secrets_master_key is None or not settings.secrets_master_key.get_secret_value().strip():
        error("IAKARE_SECRETS_MASTER_KEY", "is required: provider keys and tool credentials are stored encrypted with it")
    else:
        try:
            SecretCipher.from_setting(settings.secrets_master_key.get_secret_value())
        except SecretBackendUnavailable:
            error("IAKARE_SECRETS_MASTER_KEY", "is not a Fernet key (or a comma-separated list of them)")

    # Browsers: only the studio's own https origin.
    for origin in settings.cors_origins:
        parts = urlsplit(origin)
        if parts.scheme != "https" or (parts.hostname or "") in LOOPBACK_HOSTS:
            error("IAKARE_CORS_ORIGINS", "allows a non-https or loopback origin; list only the studio's https origin")
            break

    if not settings.qdrant_api_key and (urlsplit(settings.qdrant_url).hostname or "") not in {"qdrant", *LOOPBACK_HOSTS}:
        warning("IAKARE_QDRANT_API_KEY", "is empty for a vector store outside this installation's network")
    if settings.log_level.upper() == "DEBUG":
        warning("IAKARE_LOG_LEVEL", "DEBUG logs more than a production installation needs")
    if settings.demo_mcp_url:
        warning("IAKARE_DEMO_MCP_URL", "points new designs at the demo server (fictional data); leave it empty")
    return out


def _user_of(url: str | None) -> str | None:
    return urlsplit(url).username if url else None


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == "error"]


def main() -> int:
    findings = check(get_settings())
    print(json.dumps({"ok": not errors(findings), "findings": [asdict(f) for f in findings]}, indent=2))
    return 1 if errors(findings) else 0


if __name__ == "__main__":
    sys.exit(main())
