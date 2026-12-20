import importlib.util
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

import pytest


_REVISION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "20261221_0006_legacy_user_reconciliation.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "legacy_user_reconciliation_revision", _REVISION_PATH
)
_REVISION = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_REVISION)


def test_legacy_user_reconciliation_revision_chain_and_structure():
    assert _REVISION.revision == "20261221_0006"
    assert _REVISION.down_revision == "20261221_0005"


def test_legacy_user_reconciliation_upgrade_compiles_for_postgresql():
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        _REVISION.upgrade()

    sql = output.getvalue().upper()
    assert "SOURCE_TABLE VARCHAR(64) NOT NULL" in sql
    assert "SOURCE_USER_ID INTEGER NOT NULL" in sql
    assert "TARGET_USER_ID INTEGER NOT NULL" in sql
    assert "RESOLUTION_STATE VARCHAR(32) NOT NULL" in sql
    assert "MIGRATION_REVISION VARCHAR(80) NOT NULL" in sql
    assert (
        "CREATED_AT TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL"
        in sql
    )
    assert "PRIMARY KEY (SOURCE_TABLE, SOURCE_USER_ID)" in sql
    assert "UNIQUE (TARGET_USER_ID)" in sql
    assert (
        "FOREIGN KEY(TARGET_USER_ID) REFERENCES USERS (ID) ON DELETE RESTRICT"
        in sql
    )
    assert "CHECK (SOURCE_TABLE = 'USER')" in sql
    assert (
        "CHECK (RESOLUTION_STATE IN ('COPIED', 'MANUALLY_RECONCILED'))" in sql
    )


def test_legacy_user_reconciliation_postgresql_downgrade_checks_before_drop(
    monkeypatch,
):
    bind = Mock()
    bind.execute.return_value.first.return_value = ("existing",)
    monkeypatch.setattr(_REVISION.op, "get_bind", lambda: bind)
    drop_table = Mock()
    monkeypatch.setattr(_REVISION.op, "drop_table", drop_table)

    with pytest.raises(RuntimeError, match="Cannot drop"):
        _REVISION.downgrade()

    drop_table.assert_not_called()


def test_legacy_user_reconciliation_revision_constraints_and_downgrade(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'legacy-user-reconciliation-migration.sqlite'}"
    )
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY)"
            )
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                _REVISION.upgrade()

            inspector = inspect(connection)
            assert {
                column["name"]
                for column in inspector.get_columns("legacy_user_reconciliation")
            } == {
                "source_table",
                "source_user_id",
                "target_user_id",
                "resolution_state",
                "migration_revision",
                "created_at",
            }
            assert inspector.get_pk_constraint(
                "legacy_user_reconciliation"
            )["constrained_columns"] == ["source_table", "source_user_id"]
            columns = {
                column["name"]: column
                for column in inspector.get_columns("legacy_user_reconciliation")
            }
            assert all(
                not columns[name]["nullable"]
                for name in (
                    "source_table",
                    "source_user_id",
                    "target_user_id",
                    "resolution_state",
                    "migration_revision",
                    "created_at",
                )
            )
            assert any(
                constraint["column_names"] == ["target_user_id"]
                for constraint in inspector.get_unique_constraints(
                    "legacy_user_reconciliation"
                )
            )
            foreign_key = inspector.get_foreign_keys(
                "legacy_user_reconciliation"
            )[0]
            assert foreign_key["referred_table"] == "users"
            assert foreign_key["constrained_columns"] == ["target_user_id"]
            assert foreign_key["referred_columns"] == ["id"]
            assert foreign_key["options"]["ondelete"] == "RESTRICT"
            assert {
                constraint["name"]
                for constraint in inspector.get_check_constraints(
                    "legacy_user_reconciliation"
                )
            } == {
                "ck_legacy_user_reconciliation_source_table",
                "ck_legacy_user_reconciliation_resolution_state",
            }

            with Operations.context(context):
                _REVISION.downgrade()
            assert "legacy_user_reconciliation" not in inspect(
                connection
            ).get_table_names()
    finally:
        engine.dispose()


def test_legacy_user_reconciliation_downgrade_preserves_existing_mappings(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'legacy-user-reconciliation-downgrade.sqlite'}"
    )
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY)"
            )
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                _REVISION.upgrade()
            connection.exec_driver_sql("INSERT INTO users (id) VALUES (42)")
            connection.exec_driver_sql(
                "INSERT INTO legacy_user_reconciliation "
                "(source_table, source_user_id, target_user_id, resolution_state, "
                "migration_revision) "
                "VALUES ('user', 17, 42, 'manually_reconciled', 'test')"
            )

            with Operations.context(context):
                with pytest.raises(RuntimeError, match="Cannot drop"):
                    _REVISION.downgrade()

            assert connection.exec_driver_sql(
                "SELECT source_user_id, target_user_id "
                "FROM legacy_user_reconciliation"
            ).fetchall() == [(17, 42)]
    finally:
        engine.dispose()
