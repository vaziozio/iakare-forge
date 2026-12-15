from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IAKARE_", env_file=None)

    database_url: str = "sqlite:///./.data/iakare.db"
    # ADR-0032: migrations run as the owner; the API connects as an application role that row-level security applies
    # to. `python -m iakare_api.dbadmin setup` migrates with this URL and creates or updates that role.
    migration_database_url: str | None = None  # default: database_url
    db_app_role: str = "iakare_app"
    db_app_password: SecretStr | None = None  # needed to create the role; never logged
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
    # Worker lanes (ADR-0042): `kinds:concurrency` groups separated by `;`. Each lane claims only its job kinds, so a
    # bulk ingestion never delays an evaluation, and the other way round. Every job kind must be in exactly one lane.
    worker_lanes: str = "ingest,reindex:2;eval:1"
    # Conversations (memory turns, session values, pending and decided actions) are deleted after this many hours.
    session_retention_hours: int = 168
    job_lease_seconds: int = 600
    # Local mode (optional): an OpenAI-compatible model server on this machine, e.g. Ollama. No key, no egress.
    local_model_url: str | None = None  # e.g. http://127.0.0.1:11434/v1
    local_chat_model: str = "qwen3:1.7b"
    local_embed_model: str = "all-minilm:22m"
    local_embed_max_tokens: int | None = 256  # all-minilm:22m context per `ollama show` (Ollama 0.40.21)
    # Demo MCP server (optional, apps/mcp-demo): fictional order data. Prefills support-agent designs from the wizard.
    demo_mcp_url: str | None = None  # e.g. http://127.0.0.1:8090/mcp
    # Extra ports the operator allows for model and MCP endpoints, comma-separated (default: 80, 443, 8000, 8080, 11434).
    # Every resolved address is still checked by the SSRF guard.
    extra_endpoint_ports: str = ""
    # Wizard planner (ADR-0016): samples voted per item; in-memory cache, single-flight and limits per installation.
    planner_samples: int = 3  # hosted planners; the local model server uses 1 (slow on a laptop)
    planner_cache_ttl_seconds: int = 86_400
    planner_cache_entries: int = 256
    planner_calls_per_minute: int = 10  # 0 = no limit
    planner_daily_tokens: int = 300_000  # provider-reported input + output tokens per UTC day; 0 = no limit
    # Run traces over OTLP/HTTP (ADR-0019), off unless an endpoint is set: e.g. http://127.0.0.1:4318 (Jaeger, a
    # collector) or https://cloud.langfuse.com/api/public/otel. Headers carry the backend's credential.
    otel_endpoint: str | None = None
    otel_headers: SecretStr | None = None  # "Authorization=Basic …,x-langfuse-ingestion-version=4"; never logged
    otel_service_name: str = "iakare-runtime"
    # Langfuse (ADR-0040): traces over its OTLP endpoint and scores through its Scores API, with the project's key pair.
    # Content (question and answer) only with langfuse_content="redacted": PII-redacted and cut to 4000 characters.
    langfuse_url: str | None = None  # e.g. http://127.0.0.1:3300 (infra/compose/langfuse.yml) or https://cloud.langfuse.com
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None  # never logged
    langfuse_content: Literal["none", "redacted"] = "none"
    # Link from a run to its trace in the studio (ADR-0027): a URL template with {traceId}, e.g. Jaeger's
    # http://127.0.0.1:16686/trace/{traceId}. Unset: the trace id is shown as text.
    trace_ui_url: str | None = None
    # Online evaluation (ADR-0021): judge calls per project and UTC day (reserved before each call), and the size of
    # the in-process queue of sampled runs waiting for the judge (a full queue drops and counts).
    eval_daily_judge_calls: int = 500
    online_eval_queue_size: int = 100
    # SQLite only: how long a write waits for another writer before "database is locked" (seconds).
    sqlite_busy_timeout_s: float = 30.0
    # Authentication (ADR-0032). `local`: one user, admin of every project of `tenant_id`, loopback clients only.
    # `oidc`: bearer tokens from one issuer, roles from the memberships table; PostgreSQL only.
    auth_mode: Literal["local", "oidc"] = "local"
    oidc_issuer: str | None = None  # e.g. https://login.example.com/realms/iakare (https only, exact match)
    oidc_audience: str | None = None  # the `aud` this API expects in access tokens
    # Studio sign-in in the browser (ADR-0054): the API is a confidential client of the issuer (authorization code with
    # PKCE) and keeps a server-side session; the browser holds only an HttpOnly cookie. Off without a client id.
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None  # never logged
    oidc_scopes: str = "openid profile email"
    public_url: str | None = None  # e.g. https://forge.example.com: the redirect URI is <public_url>/auth/callback
    browser_session_hours: float = 8.0  # absolute lifetime of a studio session
    browser_session_idle_minutes: int = 60  # a session unused this long ends
    # Local mode: client addresses besides loopback, comma-separated CIDRs (Compose sets its own network range so the
    # web container's proxy can reach the API).
    local_trusted_proxies: str = ""
    # Refuse the approval of a deployment plan by the user who created it (off: one person can work alone).
    require_second_approver: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
