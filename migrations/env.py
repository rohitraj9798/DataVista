"""Alembic configuration for PostgreSQL-only schema migrations."""

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url

from datavista.database_config import normalize_database_url
from datavista.extensions import db
import datavista.models  # noqa: F401


config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _migration_database_url():
    value = os.environ.get("DATABASE_URL_UNPOOLED")
    if not value:
        raise RuntimeError(
            "Alembic requires DATABASE_URL_UNPOOLED for PostgreSQL migrations."
        )
    database_url = normalize_database_url(value)
    if make_url(database_url).get_backend_name() != "postgresql":
        raise RuntimeError(
            "Alembic migrations are PostgreSQL-only; no database changes were applied."
        )
    return database_url


database_url = _migration_database_url()
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
target_metadata = db.metadata


def run_migrations_offline():
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        version_table="alembic_version",
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
                version_table="alembic_version",
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
