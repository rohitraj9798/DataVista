# Production environment variables

Set variables in the process environment or a protected environment/secret
manager. Do not commit credentials or place them in command arguments, logs,
Docker files, or browser code. `.env.example` is a development template, not a
production configuration.

## Required production settings

| Variable | Required value / default | Purpose |
|---|---|---|
| `DATAVISTA_ENV` | `production` in Production; `preview` in Preview | Optional in Vercel Preview/Production: absent values are inferred from `VERCEL_ENV`. If set explicitly, it must match `VERCEL_ENV`. |
| `DATAVISTA_RESOURCE_ENV` | `production` in Production; `preview` in Preview | Optional in Vercel Preview/Production: absent values are inferred from `VERCEL_ENV`. If set explicitly, it must match `VERCEL_ENV`; it does not prove resource isolation. |
| `SECRET_KEY` | Required; high entropy, at least 64 non-whitespace characters and sufficient character variety | Signs sessions and protects rate-limit digests. Preview and Production startup reject missing or weak values. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and store it in a secret manager. |
| `DATABASE_URL` | Default `sqlite:///datavista.db` outside Vercel deployments; required explicitly for Vercel Preview and Production | Application SQLAlchemy URL. Local SQLite behavior is unchanged. Vercel deployments require PostgreSQL with Psycopg 3; use the Neon pooled endpoint for runtime connections. |
| `DATABASE_URL_UNPOOLED` | Required for Alembic and controlled PostgreSQL logical backups | Direct PostgreSQL URL for schema migrations and `scripts.pg_backup backup`. Alembic refuses SQLite and does not read `.env`. Do not use this direct URL for serverless request traffic or expose it in command arguments/logs. |
| `SEED_DEMO_DATA` | `false` | Synthetic rows are disabled in Preview and Production regardless of overrides. Keep disabled. |
| `FLASK_DEBUG` | `false` | Development debug toggle. Preview and Production force debug off. |
| `SESSION_COOKIE_SECURE` | `true` in Preview and Production | Preview and Production force secure cookies. The example's `false` value is only for local HTTP development. `HttpOnly`, `SameSite=Lax`, and eight-hour session lifetime are configured by the app. |
| `DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES` | 10 MiB locally; 4 MiB on Vercel | Optional lower request-body limit for CSV/XLSX uploads. The app reserves 64 KiB for multipart overhead. Values must be greater than that reserve and cannot exceed the environment default. |
| `TEMP_UPLOAD_VALIDATE_LIMIT` | `5` (1-100) | Maximum validation requests per authenticated user/company and per upload within the configured temporary-upload rate window. |
| `DATAVISTA_R2_ACCOUNT_ID` | Required on Vercel Preview and Production | Cloudflare account identifier used to construct the validated S3-compatible endpoint. |
| `DATAVISTA_R2_BUCKET` | Required on Vercel Preview and Production | Private temporary-upload bucket name. The browser cannot select a bucket. |
| `DATAVISTA_R2_ACCESS_KEY_ID` | Required on Vercel Preview and Production | Server-side R2 S3 API access key with only the required bucket operations. |
| `DATAVISTA_R2_SECRET_ACCESS_KEY` | Required on Vercel Preview and Production | Server-side secret for the R2 S3 API. Never place it in browser settings or logs. |
| `DATAVISTA_R2_UPLOAD_URL_TTL_SECONDS` | Defaults to `300`; maximum `300` | Short-lived presigned PUT URL lifetime. Values must be positive integers no greater than 300. |

When R2 variables are incomplete or absent, the Flask application can start,
but Preview upload routes return a configuration error and never fall back to
legacy multipart uploads. Complete R2 variables before enabling temporary
uploads. Credentials are validated at startup only when a complete
configuration is available and are validated again when object storage is
created for a request.

The upload request limit includes multipart encoding overhead. The UI displays
the effective maximum file size after reserving 64 KiB: approximately 9.94 MiB
locally and 3.94 MiB on Vercel. Vercel's 4 MiB application limit stays below
the platform's 4.5 MB request-body limit; it does not override Vercel's
upstream limit. The setting can lower these caps but cannot raise them.

Use an absolute SQLite path when placing the database outside the project, for
example:

```text
DATABASE_URL=sqlite:////var/lib/datavista/datavista.db
```

Ensure the directory exists, is persistent, and is writable only by the
application service account. Do not point production at a developer database or
a path under a public/static directory.

For PostgreSQL, install the hash-locked dependencies and set `DATABASE_URL` to
the pooled `postgresql+psycopg://` endpoint. Set `DATABASE_URL_UNPOOLED` only
in the controlled migration/backup environment and run Alembic as a separate
release step. The initial migration creates an empty schema; it does not copy
SQLite records. These instructions do not execute migrations or deploy the
application.

Vercel supplies `VERCEL_ENV=preview` or `VERCEL_ENV=production` for deployed
Preview and Production environments. `DATAVISTA_ENV` and
`DATAVISTA_RESOURCE_ENV` are inferred from `VERCEL_ENV` when omitted. If set
explicitly, startup rejects mismatched markers. These are
operator declarations, not proof of isolation: manually verify in the Vercel
environment settings that Preview and Production use separate Neon databases
or branches, the intended pooled `DATABASE_URL`, the correct
`DATABASE_URL_UNPOOLED` in the migration environment, and separate R2 buckets
and credentials. Do not share Preview and Production object access. Startup
rejects SQLite and does not create the Flask instance directory in the
read-only application bundle.
Startup rejects missing or incomplete R2 configuration and does not fall back
to the multipart local-upload workflow on Vercel. Local development retains its
SQLite default and can use the existing multipart workflow without R2.

Configure bucket CORS with the exact deployed application origins for each
environment (for example, the exact Preview deployment origin and the exact
Production origin), `PUT` only, and the `Content-Type` request header. Do not
use wildcard origins. The browser's `connect-src` is extended only with the
HTTPS R2 endpoint derived from the validated account ID. CORS is a browser
policy, not authentication or authorization. A presigned URL is a bearer
credential for its signed object and operation until expiration; the 300-second
maximum limits exposure but does not make a leaked URL safe.

R2 stores original uploads temporarily only. Reports and exports continue to
be generated by the existing application and are not written to R2. The server
checks object size, downloads with a strict bound, calculates SHA-256, parses
and validates the content, and marks the object for deletion in the dataset
transaction. The PUT signature binds the exact declared `Content-Length`, but
the server still treats that value as a hint and independently verifies actual
size and content before import. Cleanup retries deletion and expires abandoned
uploads. After the maximum URL lifetime plus a one-minute grace period, cleanup
also performs an idempotent deletion sweep for deleted records to remove
objects recreated by replaying a PUT URL, including late-finishing requests.
Successful sweeps are repeated no more than hourly; failures remain retryable.
This implementation has not been connected to Cloudflare and has no production
resource or credential validation. Temporary storage quotas/abuse monitoring
and provider-side enforcement behavior remain operational risks.

## Proxy trust

| Variable | Default | Purpose |
|---|---:|---|
| `PROXY_FIX_X_FOR` | `0` | Number of trusted proxy hops for client IP. |
| `PROXY_FIX_X_PROTO` | `0` | Number of trusted proxy hops for request scheme. |
| `PROXY_FIX_X_HOST` | `0` | Number of trusted proxy hops for host. |
| `PROXY_FIX_X_PORT` | `0` | Number of trusted proxy hops for port. |

Keep all counts at zero unless a controlled proxy overwrites the matching
forwarded header. Set each count to the actual trusted chain length; never trust
client-supplied forwarding headers from a public application listener.

## Authentication rate limits

All values must be valid integers within application-defined bounds.

| Variable | Default | Purpose |
|---|---:|---|
| `AUTH_LOGIN_ACCOUNT_IP_LIMIT` | `5` | Login attempts per account/IP bucket. |
| `AUTH_LOGIN_IP_LIMIT` | `30` | Login attempts per IP bucket. |
| `AUTH_LOGIN_WINDOW_SECONDS` | `900` | Login rate-limit window. |
| `AUTH_REGISTRATION_LIMIT` | `5` | Registrations per IP bucket. |
| `AUTH_REGISTRATION_WINDOW_SECONDS` | `3600` | Registration window. |
| `AUTH_INVITATION_CREATE_LIMIT` | `10` | Invitation creation attempts per user/company bucket. |
| `AUTH_INVITATION_IP_LIMIT` | `30` | Invitation creation attempts per IP bucket. |
| `AUTH_INVITATION_ACCEPT_LIMIT` | `20` | Invitation acceptance attempts per IP bucket. |
| `AUTH_INVITATION_WINDOW_SECONDS` | `3600` | Invitation rate-limit window. |
| `TEMP_UPLOAD_INITIATE_LIMIT` | `10` | Initiation attempts per authenticated user/company and IP bucket. |
| `TEMP_UPLOAD_VALIDATE_LIMIT` | `5` (1-100) | Validation attempts per authenticated user/company and per upload. |
| `TEMP_UPLOAD_RATE_WINDOW_SECONDS` | `600` | Temporary-upload initiation and validation rate-limit window. |

The defaults are intended starting values, not capacity or abuse-resistance
guarantees. The same temporary-upload window applies to initiation and
validation limits. Review them against the real proxy topology and traffic.

## Optional AI provider

| Variable | Default | Purpose |
|---|---|---|
| `LLM_API_KEY` | Empty | Optional server-side provider credential. Empty disables remote LLM use and leaves the rule-based path. |
| `LLM_API_BASE_URL` | `https://api.openai.com/v1/chat/completions` | OpenAI-compatible chat-completions endpoint. Remote URLs must use HTTPS; HTTP is accepted only for localhost. |
| `LLM_MODEL` | `gpt-4o-mini` | Provider model identifier. |
| `LLM_TIMEOUT_SECONDS` | `8` | Provider timeout, integer from 1 through 120 seconds. |

Review the provider's privacy, retention, region, and contractual terms before
enabling this feature. The provider receives the question and fixed planning
schema, not database rows or query results.

## Backup CLI variables

| Variable | Default | Purpose |
|---|---|---|
| `DATAVISTA_BACKUP_DIR` | Unset by application code; `.env.example` provides `/secure/backups/datavista` | Default destination used by the `scheduled` backup subcommand. |
| `DATAVISTA_BACKUP_RETENTION_DAYS` | `30` | Retention duration for explicit prune operations. |
| `DATAVISTA_BACKUP_PREFIX` | `datavista-` | Filename prefix matched by prune. |
| `LOG_LEVEL` | `INFO` | Logging level for the backup CLI only; it is not a complete web logging configuration. |

The backup CLI is SQLite-only. Backups contain the whole multi-tenant database
and are not encrypted by the application. Protect the destination directory,
use approved encrypted storage, and manage off-site copies separately. Pruning
requires explicit confirmation. The backup CLI loads `.env` before parsing its
environment-based command defaults; production should still supply these values
through the service environment or approved secret/configuration manager.

## PostgreSQL backup CLI variables

These settings are for a protected operator-controlled backup/restore host, not
Vercel's web runtime. `scripts.pg_backup` is separate from the SQLite backup
CLI. It uses `pg_dump`, `pg_restore`, and `age`; it streams the dump directly
into age encryption and publishes only a private encrypted archive and
integrity manifest.

| Variable | Required value / default | Purpose |
|---|---|---|
| `DATABASE_URL_UNPOOLED` | Required for `backup`; remote URLs must explicitly use an accepted TLS mode | Direct PostgreSQL connection for the backup process. Its credentials are passed to libpq through a temporary mode-`0600` passfile, not command arguments. Do not set this on Vercel for backup purposes. |
| `DATAVISTA_PG_BACKUP_DIR` | Required for backup/prune unless `--directory` is passed | Private backup directory; must not be accessible to group/other users. Store outside the application bundle and public paths. |
| `DATAVISTA_PG_BACKUP_AGE_RECIPIENT` | Required for backup; age public recipient | Encrypts each logical backup. Public recipient is not a secret, but configure it only in the controlled backup environment. |
| `DATAVISTA_PG_BACKUP_AGE_IDENTITY_FILE` | Required for backup verification, `verify`, and `restore-drill` | Path to the age private identity. It must be a regular file with no group/other permissions. Keep it separate from backup copies and protect a recovery copy. |
| `DATAVISTA_PG_BACKUP_SIGNING_KEY` | Required for backup, `verify`, and `restore-drill`; 64 lowercase hexadecimal characters encoding 32 random bytes | HMAC-SHA256 manifest-authentication key used for new backups and first for verification. Keep it in a protected secret manager, separate from backup files and the age identity. It is not passed to subprocesses or written to logs. |
| `DATAVISTA_PG_BACKUP_SIGNING_KEYS` | Optional comma-separated verification key ring | Older 64-character lowercase-hex HMAC keys for verifying backups created before rotation. Keep these only until the corresponding backups expire, then remove them. Missing or malformed key configuration fails closed. |
| `DATAVISTA_PG_BACKUP_RETENTION_DAYS` | `30` | Positive integer used by `prune`; pruning is a dry run unless `--execute` is passed. |
| `DATAVISTA_PG_RESTORE_URL` | Required only for a local restore drill | Connection URL for a new, empty, local PostgreSQL database whose name ends in `_test`. Remote hosts, non-test names, source-database matches, and nonempty targets are refused. Never point it through a local port-forward to a remote/production service. |
| `DATAVISTA_PG_RESTORE_ACKNOWLEDGE` | Required exactly for restore drills | Must equal `I_ACKNOWLEDGE_DISPOSABLE_LOCAL_TEST_DATABASE`. Missing or incorrect acknowledgement fails closed before archive verification or decryption. |
| `DATAVISTA_PG_OFFSITE_S3_ENDPOINT_URL` | Required for off-site upload | HTTPS URL for a dedicated S3-compatible provider endpoint. It must not identify the temporary-upload R2 bucket or any production application account. |
| `DATAVISTA_PG_OFFSITE_S3_BUCKET` | Required for off-site upload | Dedicated private backup bucket name. Configure as a GitHub or operator secret; never log or expose it through backup output. |
| `DATAVISTA_PG_OFFSITE_S3_REGION` | Optional adapter setting | Provider region name, when required by the S3-compatible service. |
| `DATAVISTA_PG_OFFSITE_S3_ACCESS_KEY_ID` | Required for off-site upload | S3-compatible access key identifier stored in the operator secret manager or GitHub Actions secrets. |
| `DATAVISTA_PG_OFFSITE_S3_SECRET_ACCESS_KEY` | Required for off-site upload | S3-compatible secret key. Never pass it in CLI arguments or source control. |
| `DATAVISTA_PG_OFFSITE_S3_SESSION_TOKEN` | Optional | Temporary credential session token for providers that issue scoped session credentials. |
| `DATAVISTA_PG_BACKUP_ALERT_WEBHOOK_URL` | Optional; HTTPS only | Provider-neutral HTTPS webhook for safe success/failure alerts. Delivery failures fail the operation and are visible in job logs/status. |
| `DATAVISTA_PG_OFFSITE_REMOTE_DELETE_CONFIRMED` | Required only for exact confirmed remote deletion | Must equal `DELETE_OFFSITE_POSTGRESQL_BACKUPS`; the remote-prune CLI still requires `--execute` and `--confirm-delete`. |
| `DATAVISTA_PG_OFFSITE_CONDITIONAL_WRITES_VERIFIED` | Disabled by default; no-overwrite uploads require exact opt-in | Must equal `I_HAVE_VERIFIED_S3_CONDITIONAL_WRITES` only after real-provider conditional-write testing. |
| `DATAVISTA_PG_PRODUCTION_BACKUP_OPT_IN` | Required for remote/production database URLs | Must equal `I_ACKNOWLEDGE_PRODUCTION_DATABASE_BACKUP`; local hostnames do not require this opt-in. |

The CLI does not create schedules, off-site replication, or Neon recovery
settings. Configure and monitor a daily backup outside Vercel, verify copied
archives after transfer, and confirm Neon account recovery-history availability
separately. Never put database credentials, age identity material, or connection
URLs or the signing key in shell history, source control, or logs. To rotate:
store the new key in `DATAVISTA_PG_BACKUP_SIGNING_KEY` and temporarily place
older keys in `DATAVISTA_PG_BACKUP_SIGNING_KEYS` for verification. Verify old
copies before removing old keys. The key ring is not a migration of ciphertext
and does not grant access to age-encrypted data; protect and back up the age
identity separately.

## PostgreSQL off-site setup

Provision a dedicated private S3-compatible bucket outside the temporary CSV/XLSX
upload bucket. Enable TLS, private ACLs/block-public-access, server-side
encryption, audit logs, provider-level lifecycle or snapshot policy where
available, and operator-approved recovery procedures. Store only the following
as protected operator or GitHub secrets: database URL, signing key and optional
key ring, age identity text, off-site endpoint, bucket, region, access key,
secret key, optional session token, and optional HTTPS alert webhook.

The `.github/workflows/postgresql-backup.yml` workflow is scheduled for
`02:00 UTC` daily and also supports manual `workflow_dispatch`. Scheduled runs
perform backup, verification, off-site upload, and remote verification. Automatic
remote deletion is disabled; retention is dry-run only. The workflow does not
enable remote deletion through the manual confirmation input.

Manual operator commands:

```bash
python -m scripts.pg_offsite_backup upload /secure/backups/datavista-postgres/datavista-pg-YYYYMMDDTHHMMSSZ.dump.age
python -m scripts.pg_offsite_backup remote-prune
python -m scripts.pg_offsite_backup remote-prune --execute --confirm-delete
python -m scripts.pg_offsite_backup daily --directory /secure/backups/datavista-postgres
```

The `remote-prune --execute --confirm-delete` command is destructive and also
requires `DATAVISTA_PG_OFFSITE_REMOTE_DELETE_CONFIRMED` to contain the exact
confirmation value documented above. Verify copied archives locally or from a
private recovery host before deleting the local copy or any remote pair.

Step 2 implements the adapter, workflow, authenticated upload verification,
alerts, locking, and retention logic. Cloud provisioning, real credential acceptance, conditional-write behavior,
safe compare-and-delete behavior, provider account permissions, and actual
recovery from the off-site destination have not been verified and remain
operator responsibilities. These are explicit NOT VERIFIED limitations, not
implementation failures. Do not claim production readiness until real-provider
tests demonstrate no-overwrite and safe deletion behavior.

## Vercel Flask Preview entrypoint

Vercel's Flask framework preset detects [app.py](../app.py) as the supported
root entrypoint because it exports a top-level Flask instance named `app`.
It does not require `api/index.py`, a catch-all rewrite, or a custom build
command. The existing Flask factory creates exactly one application instance;
the root entrypoint imports that instance directly.

The repository pins Python 3.13 in [.python-version](../.python-version).
This matches the project's verified Python version and Vercel's supported
Python runtimes.

Templates are in `templates/`; static assets remain in `static/`. Existing
`url_for("static", ...)` references continue to use Flask's static route.
No `public/` migration is required for the first implementation. Vercel static
assets remain CDN-compatible only after an optional future move or separate
Vercel static configuration; Flask's existing static route can serve the
current assets.
No migration or demo seeding is performed at Vercel startup. Preview startup
requires:

- `VERCEL_ENV=preview` supplied by Vercel
- `DATAVISTA_ENV=preview`
- `DATAVISTA_RESOURCE_ENV=preview`
- `SECRET_KEY` meeting the project strength requirements
- `DATABASE_URL` using `postgresql+psycopg://` and the Neon pooled endpoint
- `DATABASE_URL_UNPOOLED` using the Neon direct endpoint for a separately
  approved migration step
- `SEED_DEMO_DATA=false`
- `FLASK_DEBUG=false`
- complete private R2 variables for Preview upload functionality

For local verification, do not use a Neon or R2 credential:

```bash
PYTHON_DOTENV_DISABLED=1 \
VERCEL_ENV=preview \
DATAVISTA_ENV=preview \
DATAVISTA_RESOURCE_ENV=preview \
SECRET_KEY='<locally generated test-only value>' \
DATABASE_URL='postgresql+psycopg://<local-synthetic-user>:<local-synthetic-password>@127.0.0.1:5432/datavista_preview_test?sslmode=disable' \
DATAVISTA_R2_ACCOUNT_ID='<32-character synthetic test value>' \
DATAVISTA_R2_BUCKET='local-preview-test' \
DATAVISTA_R2_ACCESS_KEY_ID='<test-only-access-key>' \
DATAVISTA_R2_SECRET_ACCESS_KEY='<test-only-secret-key>' \
python -m pytest -q tests/test_vercel_entrypoint.py tests/test_production_config.py
```

The command above is for local configuration tests only. It does not verify
Vercel routing, Neon connectivity, R2 connectivity, migrations, or a deployment.

## Local-only settings

The provided `.env.example` sets `DATAVISTA_ENV=development`,
`SESSION_COOKIE_SECURE=false`, a blank `SECRET_KEY`, and a local SQLite URL.
Development creates an ephemeral secret if none is supplied. Do not use these
development values in production. Keep the actual `.env` file untracked and
outside source-control history.
