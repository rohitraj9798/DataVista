# System architecture

## Overview

The browser uses server-rendered Jinja pages, static CSS/JavaScript, and JSON
endpoints served by Flask. The app factory is in `datavista/__init__.py`; it
registers the web blueprint whose route definitions currently live in
`docs/routes.py`. SQLAlchemy persists application records in SQLite. Analytics,
reporting, forecasting, churn, and AI planning are Python modules called by the
routes.

```mermaid
flowchart LR
    Browser[Browser: Jinja pages, CSS, JavaScript] -->|HTTPS in a deployment / HTTP local| Flask[Flask application factory and routes]
    Flask --> Auth[Session authentication, roles, CSRF]
    Auth --> Tenant[Tenant-scoped query and write enforcement]
    Tenant --> Services[Analytics, finance, exports, ML, AI plan validation]
    Services --> ORM[SQLAlchemy ORM]
    ORM --> DB[(SQLite)]
    Services -. optional: question + fixed plan instructions .-> Provider[Configured HTTPS OpenAI-compatible provider]
    Provider -. structured candidate plan .-> Services
    Browser -->|Authenticated initiation / validation / completion| UploadAPI[Temporary upload API]
    UploadAPI -->|Short-lived signed PUT| PrivateR2[(Private Cloudflare R2 temporary bucket)]
    PrivateR2 -->|Bounded GET + server SHA-256| Validate[Bounded parsing, validation, normalization]
    Validate --> Tenant
    Tenant -->|Dataset + delete_pending in one transaction| ORM
    UploadAPI -->|Delete after commit; retry via cleanup CLI| PrivateR2
    CDN[Third-party CDN assets where used] --> Browser
```

The external LLM provider is optional and is called only when `LLM_API_KEY` is
configured. Database rows and computed query results are not sent to the
provider by the plan-generation path. Users should still avoid placing personal
or confidential information in a question because the question itself can be
sent to that provider.

## Request and data flow

1. `app.py` calls `datavista.create_app()`, which loads environment settings,
   configures Flask extensions, registers the routes, and configures SQLite
   foreign-key enforcement on application connections.
2. A request loads the authenticated user and company from the session. Route
   decorators enforce login and, where needed, a company role.
3. ORM select events attach company criteria to tenant-owned models. Before
   writes flush, tenant checks assign or verify the company and validate related
   records. Composite foreign keys add a database-level barrier against
   cross-company relationships.
4. Local upload routes keep their bounded multipart behavior. On Vercel
   Preview/Production, the browser instead uploads directly to a private R2
   temporary bucket using a short-lived server-signed URL. Completion checks
   actual size, bounded-downloads the object, hashes and parses its contents,
   then saves dataset metadata, normalized rows, and `delete_pending` together.
   The object is deleted only after that transaction commits. A bounded cleanup
   CLI retries deletion and expires abandoned records. It also periodically
   sweeps deleted records to remove an object recreated by replay of a
   presigned URL.
5. Analytics and report services read the selected tenant-owned dataset.
   Financial summaries preserve missing values instead of treating unavailable
   COGS/profit as zero.
6. Forecast and churn services apply eligibility checks and chronological
   validation. Results can explicitly return insufficient-data states.
7. For AI questions, the app creates a rule-based plan and, if configured,
   optionally asks the provider for a constrained candidate plan. The
   application validates that plan against allowed fields, metrics, filters,
   and dataset values before its own analytics code runs. Model output cannot
   issue SQL.

## Main components

| Component | Responsibility |
|---|---|
| `app.py` | Starts the Flask app in local development and exports the WSGI `app`. |
| `datavista/__init__.py` | Application factory, configuration validation, CSRF, error handling, SQLite connection setup, and route registration. |
| `docs/routes.py` | Authentication, tenant/user management, imports, dashboard, analytics, reports, ML, AI, and health endpoints. |
| `datavista/models.py` | SQLAlchemy entities, tenant ownership columns, constraints, and ORM relationships. |
| `datavista/object_storage.py`, `datavista/temporary_uploads.py` | Injectable S3-compatible R2 adapter, safe upload lifecycle, processing claims, and bounded cleanup. |
| `datavista/tenancy.py` | Request-company resolution, ORM query scoping, write checks, and related-record ownership checks. |
| `datavista/analytics.py`, `datavista/executive_dashboard.py`, `datavista/financials.py` | Normalized dataset reads, dashboard metrics, and financial completeness rules. |
| `datavista/reporting.py` | CSV, PDF, and Excel report generation. |
| `datavista/ml_analytics.py` | Customer segments, churn proxy, and forecast calculations. |
| `datavista/intelligence.py` | Rule-based and optional provider-assisted plan generation, plan validation, analytics answers, and supported forecast/churn summaries. |
| `datavista/database.py`, `datavista/schema_migrations.py` | SQLite table creation, compatibility steps, tenant migrations, and integrity checks. |
| `migrations/` | PostgreSQL-only Alembic baseline for new empty schemas; no data transfer. |
| `scripts/db_backup.py` | Verified SQLite backup, restore, isolated restore-drill, and explicit pruning commands. |

## Trust boundaries and security controls

- Browser input is untrusted. Upload parsing, route schemas, query-plan
  validation, and role checks are server-side.
- R2 holds temporary uploads only, never reports or exports. Tenant-scoped
  record IDs authorize server operations; object keys and bucket names are
  server-controlled. Presigned URLs bind the declared content length and are
  short-lived bearer credentials; recurring cleanup sweeps handle replay after
  the initial object deletion. CORS must use exact application origins but is
  not authorization.
- Session identity determines company scope; a client-supplied company ID does
  not select another tenant.
- CSRF protection applies to browser state-changing requests.
- AI output is data, not an instruction to execute. The plan validator
  allowlists metrics, groupings, filters, and limits.
- SQLite is the development default and retains its migration and backup tools.
  PostgreSQL uses Psycopg 3 and an Alembic baseline for new empty schemas;
  SQLite-to-PostgreSQL data transfer and PostgreSQL backup automation remain
  unimplemented.
- Browser assets can use third-party CDNs. Their availability and supply-chain
  configuration are external dependencies.

## Deployment status

The repository documents a possible Nginx → loopback Gunicorn → protected
SQLite-file topology, but no deployment is configured or claimed. Docker,
staging, production capacity, TLS operations, and external backup replication
have not been validated. See [production deployment](production_deployment.md)
and the [readiness checklist](production_readiness_checklist.md).
