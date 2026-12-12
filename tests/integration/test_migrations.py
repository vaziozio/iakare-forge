from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text

from iakare_api.db import make_engine
from iakare_api.models import Base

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


def test_project_status_migrates_a_project_that_has_stacks(db_url):
    """0012 on a populated database: every existing project becomes active, and its stacks stay (a batch copy of
    `projects` failed on SQLite once stacks referenced it)."""
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "0011")
    engine = make_engine(db_url)
    now = "2026-12-12 00:00:00"
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO tenants (id, name, created_at) VALUES ('t-mig', 't', :now)"), {"now": now})
        conn.execute(text("INSERT INTO projects (id, tenant_id, name, created_at) VALUES ('p-mig', 't-mig', 'p', :now)"), {"now": now})
        conn.execute(
            text(
                "INSERT INTO stacks (id, tenant_id, project_id, name, draft, draft_version, draft_semantic_hash, "
                "latest_revision, created_at, updated_at) "
                "VALUES ('s-mig', 't-mig', 'p-mig', 's', '{}', 1, 'h', 0, :now, :now)"
            ),
            {"now": now},
        )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM projects WHERE id = 'p-mig'")).scalar_one() == "active"
        assert conn.execute(text("SELECT count(*) FROM stacks WHERE project_id = 'p-mig'")).scalar_one() == 1
    command.downgrade(cfg, "0011")
    with engine.connect() as conn:
        assert "status" not in {c["name"] for c in inspect(conn).get_columns("projects")}
    command.upgrade(cfg, "head")
    engine.dispose()
