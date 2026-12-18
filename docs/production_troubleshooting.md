# Production troubleshooting

Use these checks without printing credentials or customer data. Follow the
incident process before restarting, migrating, restoring, or changing tenant
records.

## Startup and configuration

### Production refuses to start because of `SECRET_KEY`

Set `DATAVISTA_ENV=production` and provide a cryptographically generated key of
at least 64 non-whitespace characters with sufficient variety through the
secret manager/process environment. Do not paste it into a ticket or shell
command that is recorded in history. Do not reuse the development key.

### Invalid environment value

Boolean settings must be one of `1/true/yes/on` or `0/false/no/off`. Integer
settings must be within the documented bounds. Check variable names and types
without echoing secret values.

### The app is unexpectedly in debug mode or creates demo rows

Production mode forces `DEBUG=false`, `SEED_DEMO_DATA=false`,
`SESSION_COOKIE_SECURE=true`, and `AUTO_INIT_DB=false`. Confirm the process has
`DATAVISTA_ENV=production` and that the expected release is running. Do not
enable debug or seeding to troubleshoot a production database.

## Database and migrations

### `/health` returns 503

The route could not execute a simple database query. Check service logs and the
configured SQLite path, filesystem ownership, disk space, and whether the file
or containing directory is available. Do not expose `DATABASE_URL` or database
contents in logs.

### Migration or initialization fails

Do not repeatedly rerun a failed migration against the same live database.
Stop workers and scheduled jobs, preserve the current database, verify its
backup, and inspect migration state and tenant diagnostics using an approved
copy. Run `python -m scripts.tenant_integrity` against the intended database
before choosing a recovery action. Do not manually assign tenant ownership to
make initialization pass.

The existing tenant migration and `scripts.init_db` support SQLite only. If
`initialize_database()` reports that it is SQLite-only, do not retry it against
PostgreSQL. For a new empty PostgreSQL database, set the direct
`DATABASE_URL_UNPOOLED` value and use `alembic upgrade head`. The initial
revision creates schema only; it does not migrate SQLite data. MySQL is not
supported.

## Proxy, cookies, and CSRF

### Secure cookies or login fail behind HTTPS termination

Keep production mode enabled. Verify the browser uses HTTPS, the proxy forwards
the correct scheme, and `PROXY_FIX_X_PROTO` matches the controlled proxy chain.
Only trust forwarded headers that the proxy overwrites. Do not disable Secure
cookies or CSRF as a workaround.

### Users share rate limits behind a proxy

IP-based limits use the client address resolved by Flask. Verify Nginx overwrites
the forwarded address chain, then set `PROXY_FIX_X_FOR` to the exact trusted
hop count. Do not accept client-supplied forwarded IP headers from a public
Gunicorn listener.

## Uploads, reports, and AI provider

- HTTP 413 on uploads: the app limits request bodies to 4 MiB on Vercel and
  10 MiB locally, reserving 64 KiB for multipart overhead. The displayed
  per-file limit is lower. Choose a smaller file or reduce the selected data;
  do not raise either limit without reviewing parser/resource bounds and the
  hosting provider's own request limit.
- Invalid CSV/XLSX: verify allowed fields, supported extension, workbook
  validity, row count, and workbook expansion limits. Do not retain or attach
  real customer files to diagnostic tickets.
- Formula-like exported content: keep the existing output escaping enabled; do
  not disable it to make a spreadsheet display a formula.
- AI provider errors: check provider availability and timeout using redacted
  operational logs. Confirm endpoint HTTPS and credential presence in the
  secret manager without logging the credential. Rule-based analysis remains
  available when the provider is unavailable.

## Backup and restore

### Backup verification fails

Treat the backup as unusable. Preserve it read-only for diagnosis, check that
the source database was available, and create a fresh backup to a protected
directory. A valid backup must pass both `integrity_check` and
`foreign_key_check`.

### Backup command reports unsafe permissions

Restrict the backup directory to the backup/application operator and remove
group/other write permission. Backup files should be mode `0600`. Do not change
the utility to bypass these checks.

### Restore is required

Stop all web workers and scheduled jobs. Preserve the current database and
verify the selected backup. Use the CLI restore command only with the explicit
confirmation after validating the recovery plan. Run `python -m scripts.init_db
--no-demo`, tenant diagnostics, integrity/foreign-key checks, and application
smoke tests before restarting workers. Never use a restore drill on the live
database path.

The built-in backup/restore tool supports SQLite only. PostgreSQL requires a
separately approved native backup and restore procedure; no such utility is
included or production-validated. Do not use SQLite restore commands against
PostgreSQL.
