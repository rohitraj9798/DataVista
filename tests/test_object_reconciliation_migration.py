import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


_REVISION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "20261220_0004_deleted_object_reconciliation.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "deleted_object_reconciliation_revision", _REVISION_PATH
)
_REVISION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_REVISION)


def test_reconciliation_revision_adds_and_downgrades_only_recovery_metadata(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'reconciliation-migration.sqlite'}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE stored_objects ("
                "id VARCHAR(36) PRIMARY KEY, lifecycle_status VARCHAR(24), "
                "deleted_at DATETIME)"
            )
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                _REVISION.upgrade()

            columns = {
                column["name"]
                for column in inspect(connection).get_columns("stored_objects")
            }
            assert "cleanup_reconciled_at" in columns
            assert any(
                index["name"] == "ix_stored_objects_cleanup_reconciliation"
                for index in inspect(connection).get_indexes("stored_objects")
            )

            with Operations.context(context):
                _REVISION.downgrade()
            remaining = {
                column["name"]
                for column in inspect(connection).get_columns("stored_objects")
            }
            assert remaining == {"id", "lifecycle_status", "deleted_at"}
            assert not any(
                index["name"] == "ix_stored_objects_cleanup_reconciliation"
                for index in inspect(connection).get_indexes("stored_objects")
            )
    finally:
        engine.dispose()


def test_reconciliation_revision_follows_processing_revision():
    assert _REVISION.revision == "20261220_0004"
    assert _REVISION.down_revision == "20261220_0003"
