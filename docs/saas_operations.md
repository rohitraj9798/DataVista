# SaaS operations and deployment

## Tenant and role boundaries

Each user is associated with one company. New registration creates a company, a `business_owner`, and a free trial subscription. Company admins can manage roles and view company operations; owners and admins can invite teammates; admins, owners, and data analysts can import datasets; viewers are read-only. Tenant-facing ORM queries are scoped to the signed-in company. ORM writes require a company ID, and relationship checks reject records that point to another company's users, datasets, customers, orders, products, or sellers.

The Olist command-line importer also requires a target company ID except when a legacy workspace exists. It prefixes source IDs internally with the company ID so different companies can import the same public source without colliding with existing globally unique source-ID columns; DataVista removes that internal prefix from report-facing IDs.

Invite tokens are returned once to the inviting admin, stored only as SHA-256 hashes, expire after seven days, and cannot be reused. No outbound email service is configured: share the token through an approved private channel.

Login, registration, invitation creation, and invitation acceptance use configurable database-backed temporary rate limits. The default limits are 5 login attempts per email/IP pair and 30 per IP per 15 minutes; 5 registrations per IP per hour; 10 invitation creations per user/company and 30 per IP per hour; and 20 invitation acceptances per IP per hour. Exceeded limits return HTTP 429 with `Retry-After`; they expire automatically and do not permanently lock accounts. The limiter stores HMAC digests rather than submitted email addresses or IP addresses. These defaults can be adjusted with the `AUTH_*` environment variables in `.env.example`; initialize an existing database before deploying so the new limiter table is created.

IP-based limits use `request.remote_addr`. Behind a reverse proxy, configure `PROXY_FIX_X_FOR` to trust the correct number of proxy hops only when that proxy overwrites `X-Forwarded-For`; otherwise requests may share the proxy's address and be throttled together. Never trust forwarded client addresses from an internet-accessible application listener.

There is no password reset, account recovery, or email-verification flow, and no outbound email provider is configured. Do not treat registration as proof of email ownership or promise self-service recovery. Until a verified email provider and recovery process are implemented, account recovery requires a controlled, identity-verified administrator procedure.

## Schema migration and deployment

The initial SaaS schema revision is recorded in `schema_migrations`. The explicit initialization command adds tenant keys and operational tables, migrates legacy `business_manager`/`analyst` roles, and assigns pre-existing business data and accounts to the isolated `legacy-workspace`. It does not expose those rows to new registrations. Legacy accounts are copied only when the active `users` table is empty; account copies and their explicit reconciliation mappings are committed together. Web workers do not run schema creation or migrations at startup.

An existing SQLite database with records in both the legacy `user` and active
`users` tables but no reconciliation mappings is not classified automatically.
Initialization stops before changing account data and requires an operator to
review and map each legacy account. After a verified backup, use
`python -m scripts.init_db --prepare-legacy-user-reconciliation` to create only
the mapping schema, add explicit `manually_reconciled` rows for reviewed
source/target pairs, and rerun initialization. Do not infer identity from
matching IDs, emails, hashes, or profiles. This preparation command does not
copy or alter accounts; accounts without an approved existing target need a
separate operator-controlled transfer. See [database schema and initialization](./database.md#initialization-and-synthetic-fallback) for the mapping procedure and SQL example.

Before deploying an application version that changes the schema:

1. Stop background jobs and take a verified database backup.
2. Deploy the application and dependencies from `requirements.txt`.
3. Run schema initialization with demo data disabled.
4. Verify the migration record, tenant row counts, login, and health endpoint.
5. Start the web process and scheduled job only after those checks pass.

SQLite example:

```bash
cd /path/to/DataVista
source venv/bin/activate
python -m scripts.db_backup backup /secure/backups/datavista-before-upgrade.sqlite
python -m scripts.init_db --no-demo
sqlite3 instance/datavista.db "SELECT revision, applied_at FROM schema_migrations;"
python -m pytest -q
```

## Production configuration and WSGI startup

Set `DATAVISTA_ENV=production` and supply `SECRET_KEY` through the deployment secret manager or process environment. Production startup rejects a key shorter than 64 characters or with insufficient character variety, forces debug mode off, disables demo seeding, keeps schema initialization off, and sets session cookies to `Secure`, `HttpOnly`, and `SameSite=Lax`. The key should be generated from a cryptographically secure source, for example:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Do not store the generated value in source control or a committed `.env` file.
Configure `DATABASE_URL` for SQLite or PostgreSQL and ensure the service
account has only the required database and filesystem permissions. PostgreSQL
uses Psycopg 3 and Alembic for a new empty schema; the SQLite tenant migration
and backup tool remain SQLite-only. No SQLite data-transfer or PostgreSQL
backup/restore automation is included. MySQL is not supported.

For deployments behind a reverse proxy, configure `PROXY_FIX_X_FOR`, `PROXY_FIX_X_PROTO`, `PROXY_FIX_X_HOST`, and `PROXY_FIX_X_PORT` to the exact number of trusted proxy hops for each header. Leave unused counts at `0`. Only enable these settings when the proxy removes client-supplied forwarded headers and writes its own values; do not expose the Gunicorn listener directly to untrusted clients when trusting forwarded headers.

For an existing SQLite database, take a verified backup before initialization or migration. SQLite backup verification checks both `integrity_check` and `foreign_key_check`. Run the read-only SQLite tenant diagnostics before planning a migration with `python -m scripts.tenant_integrity`. For a first install, omit the backup step. Run schema initialization as a one-off release step, then run the production WSGI server (Gunicorn is included in `requirements.txt`):

```bash
source venv/bin/activate
export DATAVISTA_ENV=production
export SECRET_KEY='<value from your secret manager>'
export DATABASE_URL='sqlite:///datavista.db'
# Back up an existing database before the initialization/migration step:
python -m scripts.db_backup backup /secure/backups/datavista-before-upgrade.sqlite
python -m scripts.init_db --no-demo
gunicorn --workers 1 --bind 127.0.0.1:8000 app:app
```

Terminate TLS at the trusted reverse proxy and forward requests to the loopback-bound WSGI server. Do not run `python app.py` in production; it is the local development server. Keep `FLASK_DEBUG` disabled in production (the app forces debug off regardless), and do not enable demo seeding. For a multi-worker deployment, migrations must complete before workers start. Omit the backup command for a new database with no existing file to back up.

## Imports and plan limits

CSV and `.xlsx` uploads are parsed in memory. The request-body cap is 10 MiB locally and 4 MiB on Vercel, with 64 KiB reserved for multipart overhead; the effective maximum file sizes are approximately 9.94 MiB locally and 3.94 MiB on Vercel. `DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES` can lower, but not raise, the environment-specific request cap. Imports are limited to 100,000 rows, 50 MiB of uncompressed XLSX content, and 4,096 ZIP entries. Excel imports read the first worksheet. Invalid or rejected imports are logged with a short reason; uploaded source files are not retained.

Analytics CSV and report CSV/PDF exports are limited to 10,000 source rows; Excel exports are limited to 5,000 source rows. All generated export responses are limited to 4 MiB, and requests that exceed a limit receive an error rather than truncated data. Analytics CSV filters are applied before row counting; report exports count the selected dataset before applying date filters. Interactive report generation through `/api/reports/data` is also limited to 10,000 source rows; requests above the limit return HTTP 413 without silently truncating report data. The cap is checked before report date filters, so users must select a smaller dataset when it is exceeded; changing the date range alone does not bypass the cap. Parsing, report calculations, and workbook generation remain memory-intensive, request-time operations. These limits do not provide background processing or guarantee capacity for every workload; object storage and background processing are not implemented.

Free, Starter, Growth, and Enterprise subscription records have configurable dataset-count and row-count quotas in `datavista/billing.py`.

The subscription model can hold provider and subscription references, and the application rejects imports when the stored plan is inactive or its quota is exceeded. There is no checkout page, payment API client, webhook signature verification, invoice handling, or payment provider configured. Do not enable a paid plan from an untrusted request; update it only from a future verified provider adapter or a controlled administrative process.

## Audit and error monitoring

Successful login/logout, company registration, invitations, role changes, dataset import attempts, and report/analytics exports create tenant-scoped `audit_logs` entries. Admins can inspect recent event metadata through:

```text
GET /api/admin/audit?limit=50
GET /api/admin/operations
```

The `/operations` page presents the database check, persisted error count, and recent audit/error events. Unhandled authenticated-request errors store a random trace ID, route name, and exception class; exception text and stack traces are not returned to the user. Server logs contain diagnostic tracebacks, so collect and protect them as operational data. Configure log rotation and access controls in the production process manager.

The public `/health` endpoint returns only application/database availability and does not include credentials or internal exception details.

## Scheduled reports

Run the idempotent generator daily after the reporting day has closed. Each invocation fills missing daily, weekly, and monthly periods for every active company dataset; repeated runs do not duplicate records.

```bash
cd /path/to/DataVista
source venv/bin/activate
python -m scripts.run_scheduled_reports
```

Example cron entry (adjust the application and virtual-environment paths):

```cron
15 1 * * * cd /path/to/DataVista && /path/to/DataVista/venv/bin/python -m scripts.run_scheduled_reports >> /var/log/datavista-reports.log 2>&1
```

Run the job with the same environment variables and `DATABASE_URL` as the web service. Monitor its exit status and log; the command prints the number of records created.

## SQLite backup and restore

The backup utility uses SQLite's online backup API, writes a mode-`0600` temporary file, verifies `PRAGMA integrity_check`, then atomically renames it into place:

```bash
python -m scripts.db_backup backup /secure/backups/datavista-YYYY-MM-DD.sqlite
```

Restore requires a verified source and an explicit acknowledgement. Stop the Flask process and scheduled jobs first, preserve the current database separately, then restore:

```bash
python -m scripts.db_backup backup /secure/backups/datavista-before-restore.sqlite
python -m scripts.db_backup restore /secure/backups/datavista-YYYY-MM-DD.sqlite --confirm
python -m scripts.init_db --no-demo
```

Test restore procedures regularly against an isolated copy. The built-in
utility is SQLite-only. PostgreSQL uses Alembic for empty-schema creation, but
native PostgreSQL backup/restore is not provided. MySQL is not a supported
application database.

For the full backup schedule, retention, RPO/RTO, encryption, off-site storage,
logging and restore-drill policy, see [Disaster recovery](./disaster_recovery.md).

## Subscription and service limitations

- Billing data structures, plan limits, and provider reference storage are implemented; payment collection and automatic subscription state updates are not.
- Invitations support secure token acceptance, but sending email is not configured.
- The operations dashboard is company-admin scoped; it is not a platform-wide superadmin console.
- Scheduled reports persist report snapshots; delivery by email or external notification is not configured.
- SQLite migration and backup/restore paths are covered by automated tests.
  PostgreSQL has an Alembic initial schema and optional local integration tests,
  but SQLite data transfer, PostgreSQL backup/restore, and production validation
  remain outstanding. MySQL is not supported.
