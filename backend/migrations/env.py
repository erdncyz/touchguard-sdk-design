"""Alembic environment.

The database URL comes from `Settings` (`TG_DATABASE_URL`) rather than from `alembic.ini`, so the
migration runner and the application can never disagree about which database they mean.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from app.config import get_settings
from app.db import build_engine
from app.models import Base

config = context.config
if config.config_file_name is not None:
    # `disable_existing_loggers=False` matters whenever Alembic runs in-process (a test, a startup
    # migration): the default is True, which would switch off every logger configured before this
    # point — including `touchguard.ingest`, so the audit trail would silently stop.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = build_engine(get_settings())
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # On by default so `alembic check` catches a model change that nobody wrote a migration
            # for, instead of it surfacing as a missing column in production.
            compare_type=True,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
