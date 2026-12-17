"""Database URL normalization and dialect-specific SQLAlchemy options."""

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


_POSTGRESQL_ENGINE_OPTIONS = {
    "pool_size": 1,
    "max_overflow": 0,
    "pool_pre_ping": True,
    "pool_recycle": 300,
    "pool_timeout": 10,
}


def normalize_database_url(value):
    """Use Psycopg 3 for PostgreSQL URLs without an explicit driver."""
    try:
        url = make_url(value)
    except ArgumentError:
        raise RuntimeError("DATABASE_URL must be a valid SQLAlchemy URL.") from None

    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    elif url.get_backend_name() == "postgresql" and url.drivername != "postgresql+psycopg":
        raise RuntimeError("PostgreSQL DATABASE_URL must use the Psycopg 3 driver.")

    return url.render_as_string(hide_password=False)


def engine_options_for_database(database_url):
    """Return small, health-checked pooling defaults for serverless PostgreSQL."""
    try:
        url = make_url(database_url)
    except ArgumentError:
        raise RuntimeError("DATABASE_URL must be a valid SQLAlchemy URL.") from None

    if url.get_backend_name() == "postgresql":
        if url.drivername != "postgresql+psycopg":
            raise RuntimeError("PostgreSQL DATABASE_URL must use the Psycopg 3 driver.")
        return dict(_POSTGRESQL_ENGINE_OPTIONS)
    return {}
