import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from datavista import create_app
from datavista.extensions import db
from datavista.models import User


_REVISION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "20261221_0005_user_email_normalized_uniqueness.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "user_email_normalized_migration",
    _REVISION_PATH,
)
_REVISION = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_REVISION)


def test_postgresql_user_email_model_uses_normalized_unique_index():
    email_indexes = [
        index
        for index in User.__table__.indexes
        if index.name == "ix_users_email"
    ]
    assert len(email_indexes) == 1
    compiled = str(
        CreateIndex(email_indexes[0]).compile(dialect=postgresql.dialect())
    ).lower()
    assert "unique" in compiled
    assert "lower(trim(email))" in compiled


def test_normalized_email_migration_revision_chain_and_structure():
    assert _REVISION.revision == "20261221_0005"
    assert _REVISION.down_revision == "20261220_0004"
    source = _REVISION_PATH.read_text()
    assert "lower(btrim(email))" in source
    assert "drop_index" in source
    assert "CREATE UNIQUE INDEX ix_users_email" in source
    assert "normalized email addresses exist" in source


def test_normalized_email_migration_stops_for_duplicates(monkeypatch):
    bind = Mock()
    bind.execute.return_value.first.return_value = ("duplicate@example.test",)
    monkeypatch.setattr(_REVISION.op, "get_bind", lambda: bind)
    drop_index = Mock()
    monkeypatch.setattr(_REVISION.op, "drop_index", drop_index)

    with pytest.raises(RuntimeError, match="duplicate normalized email"):
        _REVISION.upgrade()

    drop_index.assert_not_called()


def test_normalized_email_migration_replaces_exact_index(monkeypatch):
    bind = Mock()
    bind.execute.return_value.first.return_value = None
    monkeypatch.setattr(_REVISION.op, "get_bind", lambda: bind)
    drop_index = Mock()
    execute = Mock()
    monkeypatch.setattr(_REVISION.op, "drop_index", drop_index)
    monkeypatch.setattr(_REVISION.op, "execute", execute)

    _REVISION.upgrade()

    drop_index.assert_called_once_with("ix_users_email", table_name="users")
    execute.assert_called_once()
    assert "lower(btrim(email))" in execute.call_args.args[0]


def test_normalized_email_migration_downgrade_is_explicit(monkeypatch):
    bind = Mock()
    bind.execute.return_value.first.return_value = None
    monkeypatch.setattr(_REVISION.op, "get_bind", lambda: bind)
    drop_index = Mock()
    create_index = Mock()
    monkeypatch.setattr(_REVISION.op, "drop_index", drop_index)
    monkeypatch.setattr(_REVISION.op, "create_index", create_index)

    _REVISION.downgrade()

    drop_index.assert_called_once_with("ix_users_email", table_name="users")
    create_index.assert_called_once_with(
        "ix_users_email",
        "users",
        ["email"],
        unique=True,
    )
