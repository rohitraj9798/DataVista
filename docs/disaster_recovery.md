# DataVista backup and disaster recovery

## Scope and approval

P0.4 provides SQLite backup, verification, retention and isolated restore-drill
tools. PostgreSQL support now includes Psycopg 3 configuration and an Alembic
initial schema, but PostgreSQL backup/restore automation and a restore drill
are not implemented. MySQL is not supported. External object-storage providers
remain unconfigured. RPO and RTO targets below are recommendations that require
an operations-owner approval.

## Initial recovery objectives

- **Recommended RPO:** 24 hours for the initial deployment, with 1 hour as the
  future target after an operational backup monitor is in place.
- **Recommended RTO:** 4 hours for the initial deployment.
- These targets depend on verified off-site copy availability, application
  shutdown procedures, and a tested recovery environment.

No objective is claimed until the target values are approved and a restore drill
is performed against a production-class copy.

## Backup policy

Run a verified online SQLite backup once daily while the application is running.
The backup command does not stop the web process:

```bash
cd /path/to/DataVista
source venv/bin/activate
python -m scripts.db_backup backup \
  /secure/backups/datavista/datavista-$(date -u +%Y%m%d-%H%M%S).sqlite
```

For a scheduled process, the timestamped `scheduled` subcommand uses the same
environment defaults:

```bash
python -m scripts.db_backup scheduled --prune
```

`DATAVISTA_BACKUP_DIR` and `DATAVISTA_BACKUP_RETENTION_DAYS` control the
destination and retention. Pruning remains explicit even in scheduled mode.

The configured retention is 30 days by default:

```text
DATAVISTA_BACKUP_DIR=/secure/backups/datavista
DATAVISTA_BACKUP_RETENTION_DAYS=30
DATAVISTA_BACKUP_PREFIX=datavista-
```

Pruning is destructive and therefore explicit:

```bash
python -m scripts.db_backup prune /secure/backups/datavista \
  --retention-days 30 \
  --confirm
```

Every backup must pass:

- SQLite `PRAGMA integrity_check`
- SQLite `PRAGMA foreign_key_check`
- File mode `0600`
- Destination directory free of group/other write permission

The CLI logs a SHA-256 digest on successful creation and restoration. The digest
is not an encryption mechanism. Store the digest only as a transfer and corruption
check.

## PostgreSQL recovery status

The SQLite backup CLI must not be used with PostgreSQL. Before a PostgreSQL
deployment, the operations owner must approve a native backup/restore procedure
using a direct connection, secure credential handling, encrypted off-site
storage, retention, integrity verification, and a restore drill into a
disposable empty database. Keep the PostgreSQL direct URL out of application
request configuration. No PostgreSQL backup or restore command is currently
provided or validated by DataVista.

## Storage, access and encryption

- Keep backups outside `instance/`, runtime storage and public/static paths.
- Restrict backup directories to an operations service account and mode `0700`.
- Restrict backup files to mode `0600`.
- Use a host volume or approved secret-management product for encryption at rest.
- Encrypt copies before off-site transfer. Manage the encryption key separately
  from the database and application secret.
- Rotate encryption keys through the storage provider or approved key-management
  process; do not log key material.
- Configure off-site replication only after the provider and retention owner are
  approved. No cloud provider is configured by DataVista.
- Do not store plaintext application secrets or database credentials in backup
  files or backup logs.

## Alerting and logging

The backup CLI writes structured timestamped logs to stderr. Configure the process
manager or cron wrapper to:

- Alert on exit status other than zero.
- Alert when verification reports integrity or foreign-key failures.
- Alert when a backup is missing or older than the approved RPO.
- Restrict logs from containing database credentials or row contents.
- Preserve successful and failed backup attempts according to approved operations
  retention.

## Restore procedure

Never restore over the original database during an automated test or drill.

1. Stop the Flask web workers and scheduled jobs.
2. Preserve the current database in a separately named verified backup.
3. Confirm the target backup exists, is mode `0600`, and passes integrity and
   foreign-key verification.
4. Use the restore CLI only with the stopped-app acknowledgement:

```bash
python -m scripts.db_backup restore \
  /secure/backups/datavista/datavista-YYYYMMDD-HHMMSS.sqlite \
  --confirm
```

5. For SQLite only, run the initialization/migration command for the deployed
   application:

```bash
python -m scripts.init_db --no-demo
```

For PostgreSQL, restore only into a separately verified disposable target using
the future approved native procedure. Do not run `scripts.init_db` or the
SQLite restore CLI against PostgreSQL.

6. Re-run tenant diagnostics, `integrity_check`, `foreign_key_check`, login,
   authentication/rate-limit, analytics/reporting and health checks.
7. Start the web workers and scheduled jobs only after validation passes.

For a corrupted or incomplete backup, do not use or repair it in place. Reject it
and select the next newest verified backup. Escalate the failed backup and
preserve it read-only for diagnosis.

## Isolated restore drill

Create a copy in a separate temporary directory and verify it:

```bash
python -m scripts.db_backup drill \
  /secure/backups/datavista/datavista-YYYYMMDD-HHMMSS.sqlite \
  --directory /secure/drills/datavista
```

The drill:

- Never opens or replaces the live database.
- Copies the backup with mode `0600`.
- Runs SQLite integrity and foreign-key checks.
- Reports table names, migration revisions and tenant row counts.
- Must be followed by application-level analytics, reporting and authentication
  smoke tests against the drill copy.

Recommended drill frequency: quarterly initially, and before every production
database migration or restore procedure.

## Migration compatibility

Do not restore a backup created by an incompatible SQLite/Python/SQLAlchemy
version without a staging test. After restore, run `scripts.init_db --no-demo`
as a one-off migration step. A migration must not run concurrently with web
workers.

MySQL native backup and restore procedures are not implemented or assumed.
Documenting a provider-specific procedure does not make MySQL a supported
DataVista application database; MySQL migration support must also be implemented
and tested before it can be considered.
