# Production environment variables

Set variables in the process environment or a protected environment/secret
manager. Do not commit credentials or place them in command arguments, logs,
Docker files, or browser code. `.env.example` is a development template, not a
production configuration.

## Required production settings

| Variable | Required value / default | Purpose |
|---|---|---|
| `DATAVISTA_ENV` | `production` | Enables production startup validation and forced safe settings. |
| `SECRET_KEY` | Required; high entropy, at least 64 non-whitespace characters and sufficient character variety | Signs sessions and protects rate-limit digests. Production startup rejects missing or weak values. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and store it in a secret manager. |
| `DATABASE_URL` | Default `sqlite:///datavista.db` outside Vercel deployments; required explicitly for Vercel Preview and Production | Application SQLAlchemy URL. Local SQLite behavior is unchanged. Vercel deployments require PostgreSQL with Psycopg 3; use the Neon pooled endpoint for runtime connections. |
| `DATABASE_URL_UNPOOLED` | Required when running Alembic against PostgreSQL | Direct PostgreSQL URL for schema migrations and future native backup operations. Alembic refuses SQLite and does not read `.env`. Do not use this direct URL for serverless request traffic. |
| `SEED_DEMO_DATA` | `false` | Synthetic rows are disabled in production regardless of overrides. Keep disabled. |
| `FLASK_DEBUG` | `false` | Development debug toggle. Production forces debug off. |
| `SESSION_COOKIE_SECURE` | `true` in production | Production forces secure cookies. The example's `false` value is only for local HTTP development. `HttpOnly`, `SameSite=Lax`, and eight-hour session lifetime are configured by the app. |
| `DATAVISTA_UPLOAD_REQUEST_LIMIT_BYTES` | 10 MiB locally; 4 MiB on Vercel | Optional lower request-body limit for CSV/XLSX uploads. The app reserves 64 KiB for multipart overhead. Values must be greater than that reserve and cannot exceed the environment default. |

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
Preview and Production environments. Each environment must have its own
explicit PostgreSQL `DATABASE_URL`; configure separate Neon databases or
branches in Vercel's environment settings as appropriate. Startup rejects
SQLite and does not create the Flask instance directory in the read-only
application bundle. Local development retains its SQLite default and instance
directory setup.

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

The defaults are intended starting values, not capacity or abuse-resistance
guarantees. Review them against the real proxy topology and traffic.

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

## Local-only settings

The provided `.env.example` sets `DATAVISTA_ENV=development`,
`SESSION_COOKIE_SECURE=false`, a blank `SECRET_KEY`, and a local SQLite URL.
Development creates an ephemeral secret if none is supplied. Do not use these
development values in production. Keep the actual `.env` file untracked and
outside source-control history.
