from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from iakare_api.config import Settings
from iakare_api.main import create_app
from tests.integration.loopback import LOOPBACK

API_DIR = Path(__file__).resolve().parents[2] / "apps" / "api"


def alembic_config(url: str) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = url
    return cfg


@pytest.fixture
def db_url(tmp_path) -> Iterator[str]:
    pg = os.environ.get("IAKARE_TEST_DATABASE_URL")
    if pg:
        cfg = alembic_config(pg)
        command.downgrade(cfg, "base")
        command.upgrade(cfg, "head")
        yield pg
        command.downgrade(cfg, "base")
    else:
        url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture
def make_client(db_url):
    clients: list[TestClient] = []

    def factory(tenant: str = "local") -> TestClient:
        app = create_app(Settings(database_url=db_url, tenant_id=tenant))
        client = TestClient(app, client=LOOPBACK)
        clients.append(client)
        return client

    yield factory
    for c in clients:
        c.app.state.db.engine.dispose()  # type: ignore[attr-defined]


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


@pytest.fixture
def project(client) -> dict:
    r = client.post("/api/v1/projects", json={"name": "demo"})
    assert r.status_code == 201, r.text
    return r.json()
