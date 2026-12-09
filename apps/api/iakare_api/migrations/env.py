from __future__ import annotations

from alembic import context

from iakare_api.config import get_settings
from iakare_api.db import make_engine
from iakare_api.models import Base

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    settings = get_settings()
    return config.attributes.get("database_url") or settings.migration_database_url or settings.database_url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
