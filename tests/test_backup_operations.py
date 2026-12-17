import hashlib
import sqlite3
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

from datavista import create_app
from datavista.extensions import db
from datavista.models import AuditLog, Company, User
from scripts import db_backup
from scripts.db_backup import (
    _verify_sqlite,
    backup_database,
    prune_backups,
    restore_database,
    restore_drill,
)


@pytest.fixture
def backup_app(tmp_path):
    database = tmp_path / "backup-app.sqlite"
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "backup-operation-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database}",
            "AUTO_INIT_DB": True,
            "SEED_DEMO_DATA": False,
        }
    )
    return app


def test_backup_creation_verification_and_restore(backup_app, tmp_path):
    backup = tmp_path / "datavista-valid.sqlite"
    with backup_app.app_context():
        original = Company.query.count()
        created = backup_database(backup)
        _verify_sqlite(created)
        assert created.stat().st_mode & 0o777 == 0o600

        db.session.add(Company(name="Post-backup company", slug="post-backup"))
        db.session.commit()
        assert Company.query.count() == original + 1

        restored = restore_database(created)
        assert restored == Path(db.engine.url.database).resolve()
        assert Company.query.count() == original


def test_scheduled_backup_loads_dotenv_before_parsing_defaults(
    monkeypatch, tmp_path, capsys
):
    database = tmp_path / "scheduled-source.sqlite"
    backup_directory = tmp_path / "scheduled-backups"
    monkeypatch.setenv("DATAVISTA_ENV", "test")
    monkeypatch.setenv("SECRET_KEY", "isolated-backup-test-secret")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database}")
    monkeypatch.delenv("DATAVISTA_BACKUP_DIR", raising=False)
    monkeypatch.delenv("DATAVISTA_BACKUP_PREFIX", raising=False)

    def load_test_environment():
        monkeypatch.setenv("DATAVISTA_BACKUP_DIR", str(backup_directory))
        monkeypatch.setenv("DATAVISTA_BACKUP_PREFIX", "scheduled-test-")

    monkeypatch.setattr(db_backup, "load_dotenv", load_test_environment)
    monkeypatch.setattr(sys, "argv", ["db_backup", "scheduled"])

    db_backup.main()

    backups = list(backup_directory.glob("scheduled-test-*.sqlite"))
    assert len(backups) == 1
    assert "Verified backup created:" in capsys.readouterr().out


def test_corrupt_backup_is_rejected(tmp_path):
    corrupt = tmp_path / "datavista-corrupt.sqlite"
    corrupt.write_bytes(b"not a sqlite database")

    with pytest.raises(RuntimeError, match="verification failed"):
        _verify_sqlite(corrupt)


def test_integrity_and_foreign_key_failures_are_rejected(tmp_path):
    corrupt_integrity = tmp_path / "datavista-bad-integrity.sqlite"
    with sqlite3.connect(corrupt_integrity) as connection:
        connection.executescript(
            "CREATE TABLE parent(id INTEGER PRIMARY KEY); "
            "CREATE TABLE child(parent_id INTEGER REFERENCES parent(id)); "
            "INSERT INTO parent VALUES (1); "
            "INSERT INTO child VALUES (999);"
        )

    with pytest.raises(RuntimeError, match="foreign key check failed"):
        _verify_sqlite(corrupt_integrity)

    empty = tmp_path / "datavista-empty.sqlite"
    empty.touch()
    with pytest.raises(RuntimeError, match="backup is empty"):
        _verify_sqlite(empty)


def test_missing_backup_is_rejected(tmp_path):
    missing = tmp_path / "datavista-missing.sqlite"
    with pytest.raises(RuntimeError, match="backup is missing"):
        _verify_sqlite(missing)


def test_restore_drill_is_isolated_and_reports_tenant_schema(backup_app, tmp_path):
    drill_directory = tmp_path / "drill"
    backup = tmp_path / "datavista-drill.sqlite"

    with backup_app.app_context():
        company = Company.query.filter_by(slug="test-workspace").one()
        user = User(
            name="Restore Drill User",
            email="restore-drill@example.test",
            password_hash="test-hash",
            company_id=company.id,
        )
        db.session.add(user)
        db.session.commit()
        backup_database(backup)
        live_hash = hashlib.sha256(
            Path(db.engine.url.database).read_bytes()
        ).hexdigest()

    report = restore_drill(backup, drill_directory)
    drill_path = Path(report["drill_database"])

    assert drill_path.is_file()
    assert report["integrity_check"] == ["ok"]
    assert report["foreign_key_violation_count"] == 0
    assert "users" in report["tables"]
    assert "auth_rate_limits" in report["tables"]
    assert "20261215_tenant_integrity_constraints" in report["migration_versions"]
    assert report["tenant_row_counts"]["users"] >= 1
    assert hashlib.sha256(drill_path.read_bytes()).hexdigest() == report["sha256"]

    with sqlite3.connect(f"{drill_path.resolve().as_uri()}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        assert connection.execute(
            "SELECT COUNT(*) FROM users "
            "WHERE email='restore-drill@example.test'"
        ).fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

    with backup_app.app_context():
        assert hashlib.sha256(
            Path(db.engine.url.database).read_bytes()
        ).hexdigest() == live_hash


def test_restore_drill_app_can_authenticate_and_query_tenant_analytics(backup_app, tmp_path):
    backup = tmp_path / "datavista-app-drill.sqlite"
    drill_directory = tmp_path / "app-drill"

    with backup_app.app_context():
        company = Company.query.filter_by(slug="test-workspace").one()
        user = User(
            name="Drill Analyst",
            email="drill-analyst@example.test",
            password_hash="test-hash",
            company_id=company.id,
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id
        company_id = company.id
        backup_database(backup)

    report = restore_drill(backup, drill_directory)
    drill_app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "drill-app-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{Path(report['drill_database'])}",
            "AUTO_INIT_DB": False,
            "SEED_DEMO_DATA": False,
        }
    )
    with drill_app.app_context():
        restored_user = User.query.filter_by(email="drill-analyst@example.test").one()
        assert restored_user.company_id == company_id
        assert restored_user.id == user_id
        assert db.session.execute(
            text("SELECT COUNT(*) FROM auth_rate_limits")
        ).scalar_one() == 0

    client = drill_app.test_client()
    with client.session_transaction() as session:
        session["uid"] = user_id
        session["company_id"] = company_id
    response = client.get("/dashboard")
    assert response.status_code == 200


def test_retention_policy_prunes_only_expired_matching_backups(tmp_path):
    old = tmp_path / "datavista-old.sqlite"
    recent = tmp_path / "datavista-recent.sqlite"
    unrelated = tmp_path / "other.sqlite"
    old.write_bytes(b"old")
    recent.write_bytes(b"recent")
    unrelated.write_bytes(b"unrelated")

    now = Path(old).stat().st_mtime
    import os
    os.utime(old, (now - 40 * 86400, now - 40 * 86400))

    with pytest.raises(RuntimeError, match="requires confirm=True"):
        prune_backups(tmp_path, 30)

    deleted = prune_backups(tmp_path, 30, confirm=True)
    assert deleted == [old]
    assert not old.exists()
    assert recent.exists()
    assert unrelated.exists()


def test_backup_directory_must_not_be_group_or_other_writable(tmp_path):
    unsafe = tmp_path / "unsafe-backups"
    unsafe.mkdir(mode=0o777)
    unsafe.chmod(0o777)
    source = tmp_path / "valid-source.sqlite"
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE example (id INTEGER PRIMARY KEY)")

    with pytest.raises(RuntimeError, match="unsafe backup directory"):
        restore_drill(
            source,
            unsafe,
        )


def test_recovery_policy_document_exists_and_describes_required_controls():
    document = Path("docs/disaster_recovery.md")
    assert document.is_file()
    content = document.read_text()
    for required in (
        "Recommended RPO",
        "Recommended RTO",
        "integrity_check",
        "foreign_key_check",
        "restore drill",
        "isolated",
        "Stop",
        "MySQL",
    ):
        assert required.lower() in content.lower()
