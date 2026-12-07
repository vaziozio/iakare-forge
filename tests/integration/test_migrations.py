from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from evalmesh_api.db import make_engine
from evalmesh_api.models import Base

from .conftest import alembic_config


def test_upgrade_downgrade_upgrade(db_url):
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "base")
    engine = make_engine(db_url)
    assert "stacks" not in inspect(engine).get_table_names()
    command.upgrade(cfg, "head")
    assert {"projects", "stacks", "stack_revisions", "validation_runs", "audit_events"} <= set(inspect(engine).get_table_names())
    engine.dispose()


def test_models_match_migrations(db_url):
    engine = make_engine(db_url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == []
