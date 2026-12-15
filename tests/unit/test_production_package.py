"""The production package's invariants (ADR-0053), read from the files themselves.

The full stack is smoke-tested by hand against a test identity provider (docs/runbooks/install.md, "Check it"); these
tests keep the properties that test relied on from drifting.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
PROD = ROOT / "infra" / "production"
OWNER = ("IAKARE_MIGRATION_DATABASE_URL", "IAKARE_DB_APP_PASSWORD")


def compose(name: str) -> dict[str, Any]:
    return dict(yaml.safe_load((PROD / name).read_text(encoding="utf-8")))


def env_of(service: dict[str, Any]) -> dict[str, str]:
    return {k: str(v) for k, v in (service.get("environment") or {}).items()}


def test_every_service_is_hardened() -> None:
    for name, service in compose("compose.yml")["services"].items():
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name


def test_only_the_migrate_job_holds_the_owner_credentials() -> None:
    services = compose("compose.yml")["services"]
    for name, service in services.items():
        held = [k for k in env_of(service) if k in OWNER]
        assert held == ([*OWNER] if name == "migrate" else []), name
    assert "DB_OWNER" not in str(services["api"]) and "DB_OWNER" not in str(services["worker"])
    assert services["api"]["command"][0] == "uvicorn"  # not the image's default, which runs setup


def test_the_api_and_the_worker_run_signed_in_production() -> None:
    services = compose("compose.yml")["services"]
    for name in ("api", "worker"):
        env = env_of(services[name])
        assert (env["IAKARE_ENVIRONMENT"], env["IAKARE_AUTH_MODE"], env["IAKARE_DEMO_MCP_URL"]) == ("production", "oidc", ""), name
        assert "sslmode=${IAKARE_DB_SSLMODE:-require}" in env["IAKARE_DATABASE_URL"], name
    assert env_of(services["api"])["IAKARE_WORKER_ENABLED"] == "false"
    assert services["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"


def test_only_web_is_published_and_by_default_on_loopback() -> None:
    services = compose("compose.yml")["services"]
    assert [n for n, s in services.items() if s.get("ports")] == ["web"]
    assert services["web"]["ports"] == ["${IAKARE_HTTP_BIND:-127.0.0.1}:${IAKARE_HTTP_PORT:-8080}:8080"]
    assert not any(s.get("ports") for s in compose("compose.bundled.yml")["services"].values())


def test_third_party_images_are_pinned() -> None:
    for service in compose("compose.bundled.yml")["services"].values():
        image = service.get("image")
        if image:
            assert re.fullmatch(r"[\w./-]+:[\w.-]+", image) and not image.endswith(":latest"), image


def test_every_required_variable_is_in_the_example() -> None:
    required = set()
    for name in ("compose.yml", "compose.tls.yml", "compose.bundled.yml", "compose.ca.yml"):
        required |= set(re.findall(r"\$\{(\w+):\?", (PROD / name).read_text(encoding="utf-8")))
    example = {m for m in re.findall(r"^#?\s*(\w+)=", (PROD / "env.example").read_text(encoding="utf-8"), re.M)}
    assert required - example == set()


def test_tls_is_terminated_with_hsts_and_the_same_site() -> None:
    tls = (PROD / "nginx-tls.conf").read_text(encoding="utf-8")
    plain = (ROOT / "infra" / "compose" / "nginx.conf").read_text(encoding="utf-8")
    for conf in (tls, plain):
        assert "include /etc/nginx/iakare/site.conf;" in conf
    assert "Strict-Transport-Security" in tls and "return 301 https://" in tls
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in tls
