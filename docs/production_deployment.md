# Production deployment preparation

This guide documents a deployment shape; it does not deploy DataVista or certify
any provider, host, or workload. No staging or production service was available
for validation.

## Current support boundary

- SQLite remains the default and uses the existing SQLite initializer,
  tenant migration, and built-in backup tooling.
- PostgreSQL uses Psycopg 3 and Alembic for a new empty schema. The SQLite
  initializer explicitly refuses PostgreSQL, and the initial Alembic revision
  does not migrate existing SQLite records.
- PostgreSQL data transfer, native backup/restore automation, and production
  workload validation are not implemented. PostgreSQL compatibility support
  does not certify a deployment or provider.
- SQLite is appropriate only for a single-host, modest-write workload that has
  been load-tested for expected concurrency and data volume. SQLite write
  contention and local-disk availability remain operational constraints;
  automated tests do not establish capacity.
- MySQL is not supported.
- The default development server (`python app.py`) is not a production server.
- No Dockerfile, Compose file, or Docker ignore file exists. Docker was
  unavailable during this preparation, so no image configuration or build is
  claimed.

## Recommended architecture

```text
Browser
  └── HTTPS :443
      └── Nginx (TLS termination, request limits, proxy headers)
          └── Gunicorn (loopback only, app:app)
              └── SQLite file on protected persistent local storage
```

Keep TLS certificates and private keys in the host's approved certificate
management system. Do not expose Gunicorn directly to the network. Start with a
single synchronous Gunicorn worker for SQLite, then measure before changing
worker count or concurrency; no load test has established a safe scale-out
configuration.

For PostgreSQL, use the pooled runtime URL and reserve the direct
`DATABASE_URL_UNPOOLED` URL for Alembic and future backup operations. The
baseline applies only to a new empty database; no data transfer or deployment
has been performed.

Install dependencies into a release-specific virtual environment and run from
the application root, which contains `app.py`, `datavista/`, `docs/routes.py`,
`templates/`, and `static/`. Static assets are served by Flask in the current
application; there is no separate frontend build step. Nginx can proxy all
application paths initially. Validate any static-file offload or cache rules
before enabling them.

Example Gunicorn command (run as a dedicated, non-root service account):

```bash
gunicorn --workers 1 --bind 127.0.0.1:8000 \
  --access-logfile - --error-logfile - app:app
```

Set environment variables through the deployment's secret/environment manager,
not through this command line or a committed file. If using a protected
`EnvironmentFile`, keep it outside the source tree and readable only by the
service account.

Nginx must overwrite forwarded host/protocol headers and only trust the real
client-address chain configured for that host. Configure each `PROXY_FIX_X_*`
count to the exact number of controlled proxy hops for that header; leave it at
`0` otherwise. Do not enable ProxyFix for headers that an internet client can
provide directly. With one Nginx hop that overwrites the forwarded values, the
usual counts are `PROXY_FIX_X_FOR=1`, `PROXY_FIX_X_PROTO=1`, and
`PROXY_FIX_X_HOST=1`; confirm the actual topology first.

An illustrative proxy location (certificate and server-name configuration are
intentionally host-specific):

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Host $host;
}
```

Restrict the listener/firewall so only Nginx can reach Gunicorn. Configure TLS
protocols, certificates, renewal, request-body limits, timeouts, and access
logging according to the host's security baseline. Do not assume the illustrative
snippet is a complete TLS or production Nginx configuration.

## Environment and secrets

See [production environment variables](./production_environment_variables.md)
for the complete list. In production:

1. Set `DATAVISTA_ENV=production`.
2. Provide a generated, high-entropy `SECRET_KEY` of at least 64 non-whitespace
   characters with sufficient character variety. Production refuses an absent
   or weak key.
3. Set `DATABASE_URL` to the chosen supported database. For SQLite, use a
   protected file on persistent local storage, for example
   `sqlite:////var/lib/datavista/datavista.db`. For PostgreSQL, use the pooled
   Psycopg 3 URL and set `DATABASE_URL_UNPOOLED` separately for Alembic. Create
   the SQLite parent directory with ownership and permissions restricted to
   the service account.
4. Keep `FLASK_DEBUG=false`, `SEED_DEMO_DATA=false`, and do not enable automatic
   initialization. Production mode forces debug off, demo seeding off, secure
   cookies on, and automatic DB initialization off even if those values are
   overridden.
5. Keep `.env` out of source control. `.gitignore` excludes it; verify the
   release contents and secret scanning independently before publication.

The supplied `.env.example` is for local development (`DATAVISTA_ENV=development`,
`SESSION_COOKIE_SECURE=false`) and is not a production environment file. Do not
copy it unchanged to a production host.

## Database initialization and application release

Web-worker startup does not create tables or run migrations. For a new empty
SQLite database, or an approved SQLite schema upgrade:

1. For an existing database, stop application workers and scheduled jobs and
   create/verify a backup first.
2. Use the same `DATABASE_URL` and production environment settings as the web
   service.
3. Run the one-off initializer with synthetic data explicitly disabled:

   ```bash
   python -m scripts.init_db --no-demo
   ```

4. Run `python -m scripts.tenant_integrity` and confirm migration revisions,
   ownership, constraints, and orphan checks.
5. Start the Gunicorn service only after initialization and validation succeed.

Do not run schema initialization concurrently with web workers or scheduled
jobs. Test every migration against a disposable copy before a production
upgrade. For PostgreSQL, set `DATABASE_URL_UNPOOLED` and run `alembic upgrade
head` as a separate step; never run `scripts.init_db` against PostgreSQL. The
Alembic baseline creates an empty schema only. PostgreSQL data migration and
recovery procedures remain unimplemented and require separate validation.

## Security and application operations

- Authentication, tenant-scoped queries/writes, CSRF, database-backed auth
  throttling, secure production cookies, and generic production error responses
  are implemented and covered by tests. See [the security audit](../P2_3_SECURITY_AUDIT.md).
- `/health` performs a lightweight database availability check and returns
  `503` if unavailable. It is not a complete readiness, migration, or dependency
  health check.
- Upload handling is bounded by the configured request, file, row, and
  workbook-size limits. Local multipart uploads are not retained after their
  request; R2 uploads are temporary and deleted after the dataset transaction.
  These limits are not a substitute for host-level request limits and monitoring.
- The optional LLM provider is disabled when `LLM_API_KEY` is empty. A remote
  endpoint must use HTTPS. Review provider privacy, retention, region, and
  contractual terms before enabling it.
- The application logs diagnostic tracebacks for unhandled errors. User-facing
  responses do not include exception text. Restrict, rotate, monitor, and retain
  server logs according to an approved policy; do not log environment values,
  database credentials, API keys, or imported row contents.
- Configure and monitor daily report jobs separately. No process manager,
  scheduler, email delivery, payment processor, or alerting provider is included.

## Backups and recovery

The built-in backup utility is SQLite-only. It verifies `integrity_check` and
`foreign_key_check`, writes backup files with mode `0600`, and logs a SHA-256
digest. It does not encrypt backups or replicate them off-host. Backups contain
the complete database (all tenants, password hashes, audit records, and business
records); restrict access accordingly.

Example backup:

```bash
python -m scripts.db_backup backup \
  /secure/backups/datavista/datavista-YYYYMMDD.sqlite
```

Example isolated restore drill:

```bash
python -m scripts.db_backup drill \
  /secure/backups/datavista/datavista-YYYYMMDD.sqlite \
  --directory /secure/drills/datavista
```

For an actual restore, stop all web workers and scheduled jobs first, preserve
the current database, and then use the explicit `--confirm` restore command
described in [disaster recovery](./disaster_recovery.md). Re-run SQLite
initialization and tenant diagnostics before restarting workers. Automated
drills must use an isolated copy and must never overwrite the live database.
Encryption, off-site replication, monitoring, RPO/RTO approval, and MySQL
recovery remain operational work.

## Temporary upload cleanup

The scheduler-independent cleanup service handles expired pending/uploads,
expired processing leases, objects whose deletion is pending, and a final
deletion sweep for already-deleted records after the maximum presigned URL
lifetime plus a one-minute grace period. This removes objects recreated by
replay, including late-finishing requests. Successful sweeps are repeated no
more than hourly, and failures remain retryable. It processes at most 500
records per invocation and logs only status and record/tenant IDs. Run a dry-run
first:

```bash
python -m scripts.cleanup_temporary_uploads --batch-size 50
```

Apply deletions only after reviewing the dry-run:

```bash
python -m scripts.cleanup_temporary_uploads --batch-size 50 --execute
```

The command uses the configured local application database and private R2
settings; it does not initialize or migrate the database. Schedule it later
with an approved platform scheduler or a protected system timer, using separate
Preview and Production settings. No Vercel Cron or other scheduler is
configured by this change. Ensure CLI output and logs remain private. Cleanup
and deletion retries are idempotent, but a delayed scheduler means abandoned
objects can remain past their expiry.

Bucket CORS must list exact app origins and allow only the required `PUT` and
`Content-Type`; CORS is not authorization. The private bucket and short-lived
presigned PUT URL are additional controls, not proof of uploader identity once
a URL is leaked. The implementation has only fake-storage tests: no Cloudflare
connectivity, bucket policy, CORS rule, credential, or production workload was
validated. Presigned PUT URLs are replayable bearer credentials until expiry;
cleanup's recurring delayed sweep is the recovery control for post-delete
replay. It only runs when the CLI is invoked; no scheduler is configured.

## Readiness decision

The source contains production safeguards and an SQLite/Gunicorn deployment
path, but no staging environment, managed secrets, TLS proxy, production storage,
capacity test, or operational backup monitoring was validated here. The current
application is **not ready for production deployment**. Staging readiness is
also **not established** until a disposable staging host validates deployment,
SQLite persistence, proxy trust, migrations, backup/restore, and workload
behavior.
