import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


_REVISION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "20261220_0003_temporary_object_processing.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "temporary_object_processing_revision", _REVISION_PATH
)
_REVISION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_REVISION)


def test_processing_lease_revision_adds_only_recovery_metadata(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'processing-migration.sqlite'}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE stored_objects ("
                "id VARCHAR(36) PRIMARY KEY, lifecycle_status VARCHAR(24))"
            )
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                _REVISION.upgrade()

            columns = {
                column["name"]
                for column in inspect(connection).get_columns("stored_objects")
            }
            assert {
                "processing_claim_id",
                "processing_lease_expires_at",
                "processing_attempts",
            }.issubset(columns)
            assert any(
                index["name"] == "ix_stored_objects_processing_lease"
                for index in inspect(connection).get_indexes("stored_objects")
            )
            with Operations.context(context):
                _REVISION.downgrade()
            remaining = {
                column["name"]
                for column in inspect(connection).get_columns("stored_objects")
            }
            assert remaining == {"id", "lifecycle_status"}
    finally:
        engine.dispose()


def test_processing_revision_follows_temporary_object_metadata():
    assert _REVISION.revision == "20261220_0003"
    assert _REVISION.down_revision == "20261218_0002"
