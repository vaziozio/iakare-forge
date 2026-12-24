from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.pool import NullPool

from iakare_api.config import Settings
from iakare_api.main import create_app
from tests.integration.loopback import LOOPBACK

API_DIR = Path(__file__).resolve().parents[2] / "apps" / "api"


def alembic_config(url: str) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = url
    return cfg


def _recreate(admin: Engine, name: str, template: str | None = None) -> None:
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else "")))


@pytest.fixture(scope="session")
def migrated(tmp_path_factory) -> Iterator[str]:
    """One database with every migration applied, copied for each test: running them all again per test was most of the
    suite's time. test_migrations.py still walks them up and down on its own copy."""
    pg = os.environ.get("IAKARE_TEST_DATABASE_URL")
    if not pg:
        path = tmp_path_factory.mktemp("db") / "migrated.db"
        command.upgrade(alembic_config(f"sqlite:///{path.as_posix()}"), "head")
        yield str(path)
        return
    base = make_url(pg)
    admin = create_engine(base, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    name = f"{base.database}_migrated"
    _recreate(admin, name)
    command.upgrade(alembic_config(base.set(database=name).render_as_string(hide_password=False)), "head")
    yield name
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def db_url(tmp_path, migrated) -> Iterator[str]:
    """A database of its own for the test. On PostgreSQL it is created next to the one in IAKARE_TEST_DATABASE_URL, whose
    user must be able to create databases; that one is only connected to, never changed."""
    pg = os.environ.get("IAKARE_TEST_DATABASE_URL")
    if not pg:
        shutil.copyfile(migrated, tmp_path / "test.db")
        yield f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
        return
    base = make_url(pg)
    admin = create_engine(base, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    name = f"{base.database}_test"
    _recreate(admin, name, migrated)
    yield base.set(database=name).render_as_string(hide_password=False)
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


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
