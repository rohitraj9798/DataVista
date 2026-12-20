import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from datavista.models import StoredObject


_REVISION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "20261218_0002_temporary_object_metadata.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "temporary_object_metadata_revision", _REVISION_PATH
)
_REVISION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_REVISION)


def test_postgresql_model_schema_compiles_with_tenant_constraints():
    sql = str(CreateTable(StoredObject.__table__).compile(dialect=postgresql.dialect()))

    assert "CREATE TABLE stored_objects" in sql
    assert "fk_stored_objects_company_dataset" in sql
    assert "fk_stored_objects_company_creator" in sql
    assert "ck_stored_objects_lifecycle_status" in sql


def test_alembic_revision_upgrade_and_downgrade_are_scoped(tmp_path):
    database_path = tmp_path / "alembic-object-metadata.sqlite"
    engine = create_engine(f"sqlite:///{database_path}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE companies (id INTEGER PRIMARY KEY)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE dataset_imports ("
                "id INTEGER NOT NULL, company_id INTEGER NOT NULL, "
                "UNIQUE(company_id, id))"
            )
            connection.exec_driver_sql(
                "CREATE TABLE users ("
                "id INTEGER NOT NULL, company_id INTEGER NOT NULL, "
                "UNIQUE(company_id, id))"
            )
            connection.exec_driver_sql(
                "CREATE TABLE unrelated_records (id INTEGER PRIMARY KEY, value TEXT)"
            )
            connection.exec_driver_sql(
                "INSERT INTO unrelated_records (id, value) VALUES (1, 'preserved')"
            )

            context = MigrationContext.configure(connection)
            with Operations.context(context):
                _REVISION.upgrade()

            inspector = inspect(connection)
            assert "stored_objects" in inspector.get_table_names()
            assert "unrelated_records" in inspector.get_table_names()

            with Operations.context(context):
                _REVISION.downgrade()

            inspector = inspect(connection)
            assert "stored_objects" not in inspector.get_table_names()
            assert "dataset_imports" in inspector.get_table_names()
            assert "users" in inspector.get_table_names()
            assert connection.exec_driver_sql(
                "SELECT value FROM unrelated_records WHERE id=1"
            ).scalar_one() == "preserved"
    finally:
        engine.dispose()


def test_revision_chain_is_additive():
    assert _REVISION.revision == "20261218_0002"
    assert _REVISION.down_revision == "20261218_0001"
