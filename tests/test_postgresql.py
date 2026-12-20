import importlib.util
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    Table,
    create_engine,
    insert,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, IntegrityError
from sqlalchemy.schema import CreateIndex, CreateTable

import datavista
from datavista import create_app
from datavista.database import initialize_database
from datavista.database_config import (
    engine_options_for_database,
    normalize_database_url,
)
from datavista.database_types import UTCDateTime
from datavista.extensions import db
from datavista.models import AuditLog, Company, Customer, Order
from datavista.rate_limiting import clear_rate_limit, consume_rate_limits


def _load_migration(filename, module_name):
    path = Path(__file__).parents[1] / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_EMAIL_UNIQUENESS_MIGRATION = _load_migration(
    "20261221_0005_user_email_normalized_uniqueness.py",
    "postgresql_user_email_migration",
)
_LEGACY_RECONCILIATION_MIGRATION = _load_migration(
    "20261221_0006_legacy_user_reconciliation.py",
    "postgresql_legacy_user_reconciliation_migration",
)


def test_postgresql_urls_use_psycopg_three_and_small_pooling():
    url = normalize_database_url(
        "postgresql://demo:synthetic@localhost/datavista_test"
    )

    assert make_url(url).drivername == "postgresql+psycopg"
    assert engine_options_for_database(url) == {
        "pool_size": 1,
        "max_overflow": 0,
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "pool_timeout": 10,
    }


def test_sqlite_configuration_remains_unchanged():
    url = "sqlite:///datavista.db"

    assert normalize_database_url(url) == url
    assert engine_options_for_database(url) == {}


def test_models_and_indexes_compile_for_postgresql():
    for table in db.metadata.sorted_tables:
        assert "CREATE TABLE" in str(
            CreateTable(table).compile(dialect=postgresql.dialect())
        )
        for index in table.indexes:
            assert "CREATE " in str(
                CreateIndex(index).compile(dialect=postgresql.dialect())
            )

    orders_foreign_keys = {
        tuple(column.name for column in constraint.columns)
        for constraint in Order.__table__.foreign_key_constraints
    }
    assert ("company_id", "customer_id") in orders_foreign_keys


def test_utc_datetime_normalizes_aware_values_without_changing_naive_values():
    value = datetime(
        2026,
        1,
        2,
        9,
        30,
        tzinfo=timezone(timedelta(hours=5, minutes=30)),
    )
    expected = datetime(2026, 1, 2, 4, 0)
    type_ = UTCDateTime()

    assert type_.process_bind_param(value, postgresql.dialect()) == expected
    assert type_.process_bind_param(expected, postgresql.dialect()) == expected
    assert type_.process_bind_param(
        expected.replace(tzinfo=timezone(timedelta(0))), postgresql.dialect()
    ) == expected
    assert type_.process_bind_param(None, postgresql.dialect()) is None


def test_sqlite_naive_datetime_storage_round_trip_is_unchanged():
    metadata = MetaData()
    timestamps = Table(
        "timestamps",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("value", UTCDateTime(), nullable=False),
    )
    engine = create_engine("sqlite://")
    expected = datetime(2026, 1, 2, 4, 0)

    try:
        metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(insert(timestamps).values(value=expected))
            actual = connection.execute(select(timestamps.c.value)).scalar_one()

        assert actual == expected
        assert actual.tzinfo is None
    finally:
        engine.dispose()


def test_postgresql_app_config_does_not_connect_and_initializer_refuses_ddl(
    monkeypatch,
):
    monkeypatch.setattr(datavista, "load_dotenv", lambda: None)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "postgres-config-test-secret",
            "SQLALCHEMY_DATABASE_URI": (
                "postgresql://synthetic:synthetic@localhost/datavista_test"
            ),
            "AUTO_INIT_DB": False,
        }
    )

    assert app.config["SQLALCHEMY_DATABASE_URI"].startswith(
        "postgresql+psycopg://"
    )
    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"]["pool_size"] == 1
    assert app.config["SQLALCHEMY_ENGINE_OPTIONS"]["max_overflow"] == 0

    monkeypatch.setattr(db, "create_all", lambda: pytest.fail("DDL was attempted"))
    with app.app_context(), pytest.raises(RuntimeError, match="SQLite-only"):
        initialize_database()


def _local_postgresql_url():
    value = os.environ.get("DATAVISTA_TEST_POSTGRES_URL")
    if not value:
        pytest.skip("Set DATAVISTA_TEST_POSTGRES_URL for local PostgreSQL integration tests.")
    try:
        url = make_url(value)
    except ArgumentError:
        pytest.fail("DATAVISTA_TEST_POSTGRES_URL is not a valid SQLAlchemy URL.")
    if (
        url.drivername != "postgresql+psycopg"
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or not url.database
        or not url.database.endswith("_test")
    ):
        pytest.fail(
            "PostgreSQL integration tests require Psycopg 3 and a local *_test database."
        )
    return normalize_database_url(value)


@pytest.fixture(scope="module")
def local_postgresql_app(monkeypatch_module):
    database_url = _local_postgresql_url()
    monkeypatch_module.setattr(datavista, "load_dotenv", lambda: None)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "local-postgresql-integration-test",
            "SQLALCHEMY_DATABASE_URI": database_url,
            "SQLALCHEMY_ENGINE_OPTIONS": {
                "pool_size": 8,
                "max_overflow": 0,
                "pool_pre_ping": True,
            },
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )
    with app.app_context():
        required_tables = set(db.metadata.tables) | {"alembic_version"}
        present_tables = set(inspect(db.engine).get_table_names())
        if not required_tables.issubset(present_tables):
            pytest.fail(
                "The empty local test database must be prepared with "
                "`alembic upgrade head` before PostgreSQL integration tests."
            )
        _assert_database_tables_empty()
    yield app
    with app.app_context():
        _assert_database_tables_empty()
        db.engine.dispose()


@pytest.fixture(scope="module")
def monkeypatch_module():
    patch = pytest.MonkeyPatch()
    yield patch
    patch.undo()


def _assert_database_tables_empty():
    for table in db.metadata.sorted_tables:
        row_count = db.session.execute(
            select(text("COUNT(*)")).select_from(table)
        ).scalar_one()
        if row_count:
            pytest.fail(
                "PostgreSQL integration tests require an empty disposable test database."
            )


@pytest.fixture
def local_postgresql_migration_connection():
    engine = create_engine(_local_postgresql_url())
    schema_name = f"datavista_migration_{uuid4().hex}"
    with engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema_name}"')
    connection = engine.connect()
    try:
        connection.exec_driver_sql(f'SET search_path TO "{schema_name}"')
        connection.commit()
        yield connection
    finally:
        connection.close()
        with engine.begin() as cleanup:
            cleanup.exec_driver_sql(f'DROP SCHEMA "{schema_name}" CASCADE')
        engine.dispose()


def _run_postgresql_migration(connection, migration, operation):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        getattr(migration, operation)()


@pytest.mark.postgresql
def test_postgresql_email_and_legacy_migrations_upgrade_and_downgrade(
    local_postgresql_migration_connection,
):
    connection = local_postgresql_migration_connection
    with connection.begin():
        connection.exec_driver_sql(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(120) NOT NULL)"
        )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX ix_users_email ON users (email)"
        )
        _run_postgresql_migration(
            connection, _EMAIL_UNIQUENESS_MIGRATION, "upgrade"
        )
        index_definition = connection.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND indexname = 'ix_users_email'"
            )
        ).scalar_one()
        assert "UNIQUE INDEX" in index_definition.upper()
        assert "LOWER" in index_definition.upper()
        assert "BTRIM" in index_definition.upper()
        connection.execute(
            text(
                "INSERT INTO users (id, email) VALUES "
                "(42, 'active@example.test'), (43, 'second@example.test')"
            )
        )
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                connection.execute(
                    text(
                        "INSERT INTO users (id, email) "
                        "VALUES (44, 'ACTIVE@example.test')"
                    )
                )

        with pytest.raises(RuntimeError, match="Injected failure"):
            with connection.begin_nested():
                _run_postgresql_migration(
                    connection, _LEGACY_RECONCILIATION_MIGRATION, "upgrade"
                )
                raise RuntimeError("Injected failure after reconciliation DDL")
        assert not inspect(connection).has_table("legacy_user_reconciliation")

        _run_postgresql_migration(
            connection, _LEGACY_RECONCILIATION_MIGRATION, "upgrade"
        )
        foreign_key = inspect(connection).get_foreign_keys(
            "legacy_user_reconciliation"
        )[0]
        assert foreign_key["referred_table"] == "users"
        assert foreign_key["constrained_columns"] == ["target_user_id"]
        assert foreign_key["referred_columns"] == ["id"]
        assert foreign_key["options"]["ondelete"] == "RESTRICT"

        connection.execute(
            text(
                "INSERT INTO legacy_user_reconciliation "
                "(source_table, source_user_id, target_user_id, resolution_state, "
                "migration_revision) "
                "VALUES ('user', 17, 42, 'manually_reconciled', 'integration-test')"
            )
        )
        invalid_mappings = (
            ("user", 17, 43, "manually_reconciled", "duplicate source"),
            ("user", 18, 42, "manually_reconciled", "duplicate target"),
            ("user", 18, 43, "invalid-state", "invalid state"),
            ("user", 18, 999, "manually_reconciled", "missing target"),
            ("other", 19, 43, "manually_reconciled", "invalid source table"),
        )
        for values in invalid_mappings:
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        text(
                            "INSERT INTO legacy_user_reconciliation "
                            "(source_table, source_user_id, target_user_id, "
                            "resolution_state, migration_revision) "
                            "VALUES (:source_table, :source_id, :target_id, "
                            ":state, :revision)"
                        ),
                        {
                            "source_table": values[0],
                            "source_id": values[1],
                            "target_id": values[2],
                            "state": values[3],
                            "revision": values[4],
                        },
                    )
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                connection.execute(text("DELETE FROM users WHERE id=42"))
        with pytest.raises(RuntimeError, match="Cannot drop"):
            _run_postgresql_migration(
                connection, _LEGACY_RECONCILIATION_MIGRATION, "downgrade"
            )
        assert connection.execute(
            text("SELECT COUNT(*) FROM legacy_user_reconciliation")
        ).scalar_one() == 1

        connection.execute(
            text("DELETE FROM legacy_user_reconciliation WHERE source_user_id=17")
        )
        _run_postgresql_migration(
            connection, _LEGACY_RECONCILIATION_MIGRATION, "downgrade"
        )
        assert not inspect(connection).has_table("legacy_user_reconciliation")

        _run_postgresql_migration(
            connection, _EMAIL_UNIQUENESS_MIGRATION, "downgrade"
        )
        index_definition = connection.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND indexname = 'ix_users_email'"
            )
        ).scalar_one()
        assert "UNIQUE INDEX" in index_definition.upper()
        assert "LOWER" not in index_definition.upper()


@pytest.mark.postgresql
def test_postgresql_normalized_email_upgrade_rejects_duplicates_without_ddl(
    local_postgresql_migration_connection,
):
    connection = local_postgresql_migration_connection
    with connection.begin():
        connection.exec_driver_sql(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(120) NOT NULL)"
        )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX ix_users_email ON users (email)"
        )
        connection.execute(
            text(
                "INSERT INTO users (id, email) VALUES "
                "(1, 'Same@example.test'), (2, 'same@example.test')"
            )
        )

        with pytest.raises(RuntimeError, match="duplicate normalized email"):
            _run_postgresql_migration(
                connection, _EMAIL_UNIQUENESS_MIGRATION, "upgrade"
            )

        index_definition = connection.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() AND indexname = 'ix_users_email'"
            )
        ).scalar_one()
        assert "UNIQUE INDEX" in index_definition.upper()
        assert "LOWER" not in index_definition.upper()
        assert connection.execute(
            text("SELECT COUNT(*) FROM users")
        ).scalar_one() == 2


@pytest.mark.postgresql
def test_postgresql_datetime_json_and_tenant_constraints(local_postgresql_app):
    with local_postgresql_app.app_context():
        connection = db.engine.connect()
        transaction = connection.begin()
        try:
            suffix = uuid4().hex
            company_a = connection.execute(
                insert(Company.__table__)
                .values(
                    name="Synthetic PostgreSQL A",
                    slug=f"synthetic-pg-a-{suffix}",
                    created_at=datetime(
                        2026,
                        1,
                        2,
                        9,
                        30,
                        tzinfo=timezone(timedelta(hours=5, minutes=30)),
                    ),
                )
                .returning(Company.id)
            ).scalar_one()
            company_b = connection.execute(
                insert(Company.__table__)
                .values(name="Synthetic PostgreSQL B", slug=f"synthetic-pg-b-{suffix}")
                .returning(Company.id)
            ).scalar_one()
            customer_b = connection.execute(
                insert(Customer.__table__)
                .values(company_id=company_b, external_id=f"synthetic-c-{suffix}")
                .returning(Customer.id)
            ).scalar_one()
            audit_id = connection.execute(
                insert(AuditLog.__table__)
                .values(
                    company_id=company_a,
                    action="postgresql-test",
                    resource_type="test",
                    details={"synthetic": True},
                )
                .returning(AuditLog.id)
            ).scalar_one()

            created_at = connection.execute(
                select(Company.created_at).where(Company.id == company_a)
            ).scalar_one()
            audit_details = connection.execute(
                select(AuditLog.details).where(AuditLog.id == audit_id)
            ).scalar_one()
            assert created_at == datetime(2026, 1, 2, 4, 0)
            assert created_at.tzinfo is None
            assert audit_details == {"synthetic": True}

            with pytest.raises(IntegrityError):
                connection.execute(
                    insert(Order.__table__).values(
                        company_id=company_a,
                        customer_id=customer_b,
                        external_id=f"synthetic-cross-tenant-{suffix}",
                    )
                )
        finally:
            transaction.rollback()
            connection.close()


@pytest.mark.postgresql
def test_business_query_library_executes_on_postgresql(local_postgresql_app):
    query_file = Path(__file__).parents[1] / "docs" / "business_queries.sql"
    sql = query_file.read_text(encoding="utf-8")
    queries = re.findall(r"(?ms)^-- Query \d+:.*?\n(.*?);", sql)

    with local_postgresql_app.app_context(), db.engine.connect() as connection:
        for query in queries:
            connection.execute(text(query)).all()


@pytest.mark.postgresql
def test_postgresql_rate_limit_updates_under_concurrent_requests(
    local_postgresql_app,
):
    key = f"synthetic-postgresql-concurrency-{uuid4().hex}"

    def consume():
        with local_postgresql_app.app_context():
            return consume_rate_limits(((key, 3, 300),))

    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: consume(), range(8)))
        assert sum(result is None for result in results) == 3
        assert sum(result is not None for result in results) == 5
    finally:
        with local_postgresql_app.app_context():
            clear_rate_limit(key)
