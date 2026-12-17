#!/usr/bin/env python3
"""Create and restore verified SQLite backups for DataVista."""

import argparse
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from sqlalchemy import text

from datavista import create_app
from datavista.extensions import db


logger = logging.getLogger("datavista.backup")


def _database_file():
    if db.engine.dialect.name != "sqlite":
        raise RuntimeError("The built-in backup utility supports SQLite databases only.")
    row = db.session.execute(text("PRAGMA database_list")).first()
    if row is None or not row[2]:
        raise RuntimeError("The active SQLite database does not have a file path.")
    return Path(row[2]).resolve()


def _verify_sqlite(path):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise RuntimeError(f"SQLite verification failed: backup is missing: {path}")
    if path.stat().st_size == 0:
        raise RuntimeError(f"SQLite verification failed: backup is empty: {path}")
    uri = f"{Path(path).resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            integrity_results = connection.execute("PRAGMA integrity_check").fetchall()
            foreign_key_violations = connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
    except sqlite3.DatabaseError as error:
        raise RuntimeError(f"SQLite verification failed for {path}: {error}") from error

    if not integrity_results or any(result[0] != "ok" for result in integrity_results):
        raise RuntimeError(f"SQLite integrity check failed for {path}.")
    if foreign_key_violations:
        raise RuntimeError(
            f"SQLite foreign key check failed for {path}: "
            f"{len(foreign_key_violations)} violation(s)."
        )


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_secure_directory(directory):
    directory = Path(directory).expanduser().resolve()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not directory.is_dir():
        raise RuntimeError(f"Backup destination is not a directory: {directory}")
    mode = directory.stat().st_mode & 0o777
    if mode & 0o022:
        raise RuntimeError(
            f"Refusing unsafe backup directory with group/other write permissions: "
            f"{directory} (mode {mode:o})"
        )
    return directory


def _safe_tenant_counts(connection):
    tenant_tables = (
        "users",
        "customers",
        "products",
        "sellers",
        "orders",
        "order_items",
        "payments",
        "reviews",
        "dataset_imports",
        "imported_sales",
        "company_invites",
        "subscriptions",
        "audit_logs",
        "scheduled_reports",
        "error_events",
    )
    existing = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    counts = {}
    for table in tenant_tables:
        if table in existing:
            counts[table] = int(
                connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
    return counts


def backup_database(destination):
    source_path = _database_file()
    destination = Path(destination).expanduser().resolve()
    _ensure_secure_directory(destination.parent)
    if source_path == destination:
        raise ValueError("The backup destination must differ from the live database.")
    if not source_path.is_file():
        raise FileNotFoundError(f"Database file not found: {source_path}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)
    try:
        source = db.engine.raw_connection()
        try:
            target = sqlite3.connect(temporary_path)
            try:
                source.driver_connection.backup(target)
                target.commit()
            finally:
                target.close()
        finally:
            source.close()
        _verify_sqlite(temporary_path)
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, destination)
        digest = _sha256(destination)
        logger.info(
            "Verified SQLite backup created: path=%s sha256=%s",
            destination,
            digest,
        )
    finally:
        temporary_path.unlink(missing_ok=True)
    return destination


def restore_database(backup_path):
    source = Path(backup_path).expanduser().resolve()
    destination = _database_file()
    if source == destination:
        raise ValueError("The backup source must differ from the live database.")
    if not source.is_file():
        raise FileNotFoundError(f"Backup file not found: {source}")
    _verify_sqlite(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f".{destination.name}.", suffix=".restore", dir=destination.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)
    try:
        shutil.copyfile(source, temporary_path)
        _verify_sqlite(temporary_path)
        os.chmod(temporary_path, 0o600)
        db.session.remove()
        db.engine.dispose(close=True)
        os.replace(temporary_path, destination)
        logger.warning(
            "Verified SQLite backup restored to live database path=%s sha256=%s",
            destination,
            _sha256(destination),
        )
    finally:
        temporary_path.unlink(missing_ok=True)
    return destination


def prune_backups(directory, retention_days, *, prefix="datavista-", confirm=False):
    """Delete only matching old SQLite backup files after explicit confirmation."""
    if not confirm:
        raise RuntimeError("Backup retention pruning requires confirm=True.")
    if not isinstance(retention_days, int) or retention_days < 1:
        raise RuntimeError("Retention days must be an integer of at least 1.")
    directory = _ensure_secure_directory(directory)
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    deleted = []
    for candidate in sorted(directory.glob(f"{prefix}*.sqlite")):
        if not candidate.is_file():
            continue
        modified = datetime.fromtimestamp(candidate.stat().st_mtime, tz=timezone.utc)
        if modified < cutoff:
            candidate.unlink()
            deleted.append(candidate)
            logger.info("Pruned expired SQLite backup: path=%s", candidate)
    return deleted


def restore_drill(backup_path, drill_directory=None):
    """Copy a backup to an isolated location and verify it without touching the live DB."""
    source = Path(backup_path).expanduser().resolve()
    _verify_sqlite(source)

    if drill_directory is None:
        with tempfile.TemporaryDirectory(prefix="datavista-restore-drill-") as parent:
            return _run_restore_drill(source, Path(parent))

    directory = _ensure_secure_directory(drill_directory)
    return _run_restore_drill(source, directory)


def _run_restore_drill(source, directory):
    drill_path = directory / "datavista-restore-drill.sqlite"
    if drill_path.exists():
        drill_path.unlink()
    shutil.copyfile(source, drill_path)
    os.chmod(drill_path, 0o600)
    _verify_sqlite(drill_path)

    uri = f"{drill_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        integrity = [
            row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()
        ]
        foreign_key_violations = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "ORDER BY name"
            ).fetchall()
        ]
        migration_versions = []
        if "schema_migrations" in tables:
            migration_versions = [
                row[0]
                for row in connection.execute(
                    "SELECT revision FROM schema_migrations "
                    "ORDER BY applied_at, revision"
                ).fetchall()
            ]
        tenant_counts = _safe_tenant_counts(connection)

    report = {
        "source_backup": str(source),
        "drill_database": str(drill_path),
        "sha256": _sha256(drill_path),
        "integrity_check": integrity,
        "foreign_key_violation_count": len(foreign_key_violations),
        "tables": tables,
        "migration_versions": migration_versions,
        "tenant_row_counts": tenant_counts,
        "live_database_untouched": True,
    }
    logger.info(
        "Restore drill passed: drill_database=%s sha256=%s",
        drill_path,
        report["sha256"],
    )
    return report


def main():
    load_dotenv()
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    backup_parser = subparsers.add_parser("backup", help="Create a verified SQLite backup.")
    backup_parser.add_argument("destination")
    restore_parser = subparsers.add_parser("restore", help="Restore a verified SQLite backup.")
    restore_parser.add_argument("source")
    restore_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required acknowledgement that the application is stopped before restore.",
    )
    drill_parser = subparsers.add_parser(
        "drill",
        help="Restore a verified backup copy into an isolated drill database.",
    )
    drill_parser.add_argument("source")
    drill_parser.add_argument("--directory")
    prune_parser = subparsers.add_parser(
        "prune",
        help="Prune matching old SQLite backups.",
    )
    prune_parser.add_argument("directory")
    prune_parser.add_argument(
        "--retention-days",
        type=int,
        default=int(os.environ.get("DATAVISTA_BACKUP_RETENTION_DAYS", "30")),
    )
    prune_parser.add_argument(
        "--prefix",
        default=os.environ.get("DATAVISTA_BACKUP_PREFIX", "datavista-"),
    )
    prune_parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required acknowledgement before deleting expired backup files.",
    )
    scheduled_parser = subparsers.add_parser(
        "scheduled",
        help="Create a timestamped backup using environment backup defaults.",
    )
    scheduled_parser.add_argument(
        "--directory",
        default=os.environ.get("DATAVISTA_BACKUP_DIR"),
    )
    scheduled_parser.add_argument(
        "--retention-days",
        type=int,
        default=int(os.environ.get("DATAVISTA_BACKUP_RETENTION_DAYS", "30")),
    )
    scheduled_parser.add_argument(
        "--prefix",
        default=os.environ.get("DATAVISTA_BACKUP_PREFIX", "datavista-"),
    )
    scheduled_parser.add_argument(
        "--prune",
        action="store_true",
        help="Prune expired matching backups after a successful backup.",
    )
    args = parser.parse_args()
    try:
        if args.action == "restore" and not args.confirm:
            parser.error("restore requires --confirm and a stopped DataVista application.")
        if args.action == "prune" and not args.confirm:
            parser.error("prune requires --confirm.")

        app = create_app({"AUTO_INIT_DB": False, "SEED_DEMO_DATA": False})
        with app.app_context():
            if args.action == "backup":
                path = backup_database(args.destination)
                print(f"Verified backup created: {path}")
                print(f"SHA-256: {_sha256(path)}")
            elif args.action == "restore":
                path = restore_database(args.source)
                print(f"Verified backup restored to: {path}")
            elif args.action == "drill":
                report = restore_drill(args.source, args.directory)
                print(json.dumps(report, indent=2))
            elif args.action == "prune":
                deleted = prune_backups(
                    args.directory,
                    args.retention_days,
                    prefix=args.prefix,
                    confirm=True,
                )
                print(f"Pruned {len(deleted)} expired backup(s).")
            elif args.action == "scheduled":
                if not args.directory:
                    raise RuntimeError(
                        "Scheduled backup requires --directory or "
                        "DATAVISTA_BACKUP_DIR."
                    )
                directory = _ensure_secure_directory(args.directory)
                timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                destination = directory / f"{args.prefix}{timestamp}.sqlite"
                path = backup_database(destination)
                print(f"Verified backup created: {path}")
                print(f"SHA-256: {_sha256(path)}")
                if args.prune:
                    deleted = prune_backups(
                        directory,
                        args.retention_days,
                        prefix=args.prefix,
                        confirm=True,
                    )
                    print(f"Pruned {len(deleted)} expired backup(s).")
    except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as error:
        logger.error("Backup operation failed: %s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
