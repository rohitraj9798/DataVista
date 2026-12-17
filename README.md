# DataVista

**Tenant-aware e-commerce analytics, reporting, and decision-support prototype**

DataVista is a Flask application for importing transaction data and exploring
sales, customers, products, financial estimates, forecasts, churn-risk
indicators, and natural-language business questions. It is an educational and
portfolio project: it has not been deployed to production, and its predictions
and estimated financial values are not audited accounting or operational
guarantees.

## Problem and objectives

Small commerce datasets often arrive as transaction files that are difficult to
reconcile, analyze, and share. DataVista provides a workflow to validate those
files, persist normalized rows by company workspace, and use one selected
dataset across dashboards, reports, and decision-support modules.

Project objectives:

- Build a modular Python/Flask application with a server-rendered UI and JSON
  APIs.
- Keep user and business data scoped to a company workspace.
- Reuse common dataset and financial calculations across dashboards and
  downloadable reports.
- Make missing inputs and model eligibility visible instead of fabricating
  financial values or predictions.
- Exercise the application with an automated test suite.

## Features

- CSV and `.xlsx` preview, validation, profiling, and tenant-scoped import.
- Filterable sales, customer, product, geographic, and executive analytics.
- Revenue, recorded discounts, COGS, estimated profit/loss, and margin with
  explicit unavailable states for incomplete inputs.
- CSV, PDF, and professionally formatted Excel exports.
- Customer segmentation, churn-risk analysis, and sales forecasts with
  chronological validation and insufficient-history responses.
- Optional natural-language Business Intelligence Assistant using a validated
  query plan; rule-based parsing remains available when no LLM key is configured.
- Company-scoped authentication, role checks, CSRF protection, and
  database-backed authentication rate limits.
- SQLite backup verification and isolated restore drills.

See [Project overview](docs/project_overview.md) for per-feature implementation
and limitations.

## Technology

- **Backend:** Python, Flask, Flask-SQLAlchemy / SQLAlchemy, Flask-WTF.
- **Database:** SQLite for local development and existing SQLite migrations;
  PostgreSQL through Psycopg 3 and Alembic for new PostgreSQL schemas.
- **Analytics and ML:** pandas, NumPy, scikit-learn.
- **Exports:** openpyxl for XLSX, ReportLab for PDF, CSV via Python/pandas.
- **Frontend:** Jinja templates, HTML, CSS, and vanilla JavaScript; Chart.js,
  Lucide icons, and GSAP are loaded from third-party CDNs where used.
- **WSGI option:** Gunicorn is declared in `requirements.txt`; it is not
  installed in every development environment.

SQLite remains the default for development and keeps its existing initializer,
migrations, and backup tools. PostgreSQL uses Psycopg 3 and the new Alembic
baseline for an empty PostgreSQL database. The SQLite initializer and backup
tools do not operate on PostgreSQL, and no SQLite-to-PostgreSQL data migration
or production deployment is included.

## Architecture

```mermaid
flowchart LR
    U[Browser: Jinja, CSS, JavaScript] --> F[Flask app and JSON routes]
    F --> A[Authentication, roles, CSRF]
    A --> T[Tenant-scoped ORM and ownership checks]
    T --> S[Analytics, reporting, ML, and AI planning]
    S --> D[(SQLite or PostgreSQL)]
    S -. optional question and fixed schema only .-> L[Configured HTTPS LLM provider]
    L -. validated structured plan .-> S
```

The optional LLM provider is used only when configured. It receives the question
and fixed planning instructions, not database rows or query results. See the
[system architecture](docs/system_architecture.md) for data flow and trust
boundaries.

## Screenshots

The following captures show the public landing page and clean, empty account,
import, and settings screens. Authentication fields are blank; the import screen
has no selected file or import history. No analytics, completed import, or
business results are represented here.

| Landing page | Create account |
|---|---|
| ![DataVista public landing page](docs/screenshots/landing.png) | ![DataVista registration form with blank fields](docs/screenshots/registration.png) |
| **Landing page.** Introduces DataVista and its design-only workspace preview. | **Registration.** Empty account-creation form; no credentials are shown. |

| Sign in | Import data |
|---|---|
| ![DataVista sign-in form with blank fields](docs/screenshots/login.png) | ![DataVista import screen with no file selected and no imports](docs/screenshots/import-empty-state.png) |
| **Sign-in.** Empty sign-in form with placeholder text only. | **Import empty state.** Upload interface before a file is selected or imported. |

| Workspace settings |
|---|
| ![DataVista workspace settings dialog](docs/screenshots/settings.png) |
| **Settings.** Preferences dialog showing dataset details, appearance, and the import action; the background is intentionally blurred. |

These are genuine application captures reviewed for visible personal information
and screenshot metadata. Keep future additions limited to verified synthetic or
public data; do not expose passwords, API keys, personal information, session
tokens, or private business data. See the [P2.8 screenshot and demo
report](P2_8_SCREENSHOT_DEMO_REPORT.md) for capture and safety guidance.

## Local setup

Requirements: Python 3.13 (the verified environment) and a virtual
environment. From the project root:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
cp .env.example .env
```

`requirements.txt` declares the project's direct dependency ranges.
[`requirements.lock`](requirements.lock) pins direct and transitive dependency
versions and includes hashes for reproducible, hash-verified installation.

The example is for local development. Its `SECRET_KEY` and `LLM_API_KEY` values
are blank, demo seeding is off, and `SESSION_COOKIE_SECURE=false` is intended
only for local HTTP. Development can use an ephemeral session key; set a local
key if sessions must survive restarts. Never commit a real `.env`.

Initialize the default SQLite database without demo records and run the local
development server:

```bash
python -m scripts.init_db --no-demo
python app.py
```

Open `http://127.0.0.1:5000`. The basic health endpoint is
`http://127.0.0.1:5000/health`. Register a company workspace, then import a
dataset from the application. Uploaded source files are processed in memory
and are not retained.

### Optional PostgreSQL setup

For a new, empty PostgreSQL database, set `DATABASE_URL` to a
`postgresql+psycopg://` SQLAlchemy URL using your local secret manager or
environment. PostgreSQL URLs without an explicit driver are normalized to
Psycopg 3. Set `DATABASE_URL_UNPOOLED` to a separate direct PostgreSQL URL for
Alembic; the migration command refuses SQLite and does not load `.env` files.
The application uses a one-connection pool by default for PostgreSQL.

```bash
alembic upgrade head
python app.py
```

The initial Alembic revision creates an empty schema only. It does not import
SQLite records. Its downgrade is intentionally disabled to prevent accidental
table/data removal. Before migrating existing records, prepare a verified
database copy, use an approved data-transfer procedure, preserve tenant IDs,
reset PostgreSQL sequences after explicit-ID inserts, and verify counts,
constraints, tenant ownership, and application behavior. No such transfer
script or production PostgreSQL backup utility is included.

### Optional synthetic demo data

Demo seeding is disabled by default. To explicitly seed the configured empty
SQLite database with synthetic demo records:

```bash
python -m scripts.init_db --seed-demo
```

Do not use synthetic data as evidence of real model quality or business results.
Production mode always disables demo seeding.

### Optional LLM provider

With `LLM_API_KEY` unset, the assistant uses its rule-based parser. A compatible
remote provider can be configured through `LLM_API_KEY`, `LLM_API_BASE_URL`,
`LLM_MODEL`, and `LLM_TIMEOUT_SECONDS`. Remote endpoints must use HTTPS. Review
provider privacy and data-processing terms before enabling it. See
[AI and ML documentation](docs/ml_and_ai_documentation.md).

## Testing

Activate the virtual environment and run:

```bash
PYTHON_DOTENV_DISABLED=1 DATAVISTA_ENV=test DATABASE_URL=sqlite:// SEED_DEMO_DATA=false FLASK_DEBUG=false python -m pytest -q
```

The explicit test environment keeps the app-level test client on in-memory
SQLite rather than the local development database. The test suite also uses
isolated fixtures and temporary databases. The latest verified full suite
passed **129 tests**; three PostgreSQL integration tests were skipped because
no local PostgreSQL test database was configured. GitHub Actions installs
from the hash-verified lock and runs this test command on every push and pull
request using Python 3.13 and Ubuntu; see the
[workflow](.github/workflows/tests.yml). Passing tests do not constitute
production validation. CI also prepares an ephemeral PostgreSQL service,
applies the initial Alembic schema, and runs the PostgreSQL integration tests
against that disposable database. See the [P2.6 final acceptance
report](P2_6_FINAL_ACCEPTANCE_REPORT.md) and the
[testing strategy](docs/testing_strategy.md).

## Security

- Production startup requires a strong environment-provided `SECRET_KEY`.
- Production forces debug off, demo seeding off, secure session cookies on, and
  database initialization off in web workers.
- Protected routes use authentication and role checks; tenant-scoped query and
  write controls are enforced by the application and database constraints.
- CSRF protection and configurable authentication rate limits are enabled.
- AI output is validated as a structured allowlisted plan; arbitrary
  model-generated SQL is not executed.
- SQLite backups verify integrity and foreign keys, but the application does
  not encrypt backups or replicate them off-site.
- PostgreSQL support covers Psycopg 3 configuration and an initial empty-schema
  migration; migration of existing SQLite rows, PostgreSQL backup/restore, and
  production workload validation remain unimplemented.

Review the [database design](docs/database_design.md), [API documentation](docs/api_documentation.md),
and [security audit](P2_3_SECURITY_AUDIT.md) before adapting the application.
Security and operational gaps are listed in the [readiness checklist](docs/production_readiness_checklist.md).

## Known limitations

- SQLite and PostgreSQL are supported application database backends. MySQL is
  not supported. PostgreSQL data migration, backup/restore automation, and
  production deployment validation remain unimplemented.
- SQLite capacity, write contention, and multi-worker behavior have not been
  load-tested against a target workload.
- No production or staging deployment, Docker image, hosting provider, managed
  secret store, or TLS proxy is configured.
- Backup encryption, off-site replication, monitoring, and alerting are
  operational tasks, not built-in services.
- Churn scores are estimates of a 90-day inactivity proxy, not confirmed churn.
  Forecasts and churn outputs are withheld when data eligibility checks fail.
- Profit and loss values are estimates. Costs and discounts may be unavailable;
  Olist does not provide product cost or discounts.
- Password reset, email delivery, payment processing, and subscription
  webhooks are not implemented.

## Future improvements

- Implement and validate SQLite-to-PostgreSQL data transfer and PostgreSQL
  recovery tooling before migrating existing records.
- Validate workload limits, backup recovery, proxy settings, and monitoring in
  an isolated staging deployment.
- Add a supported container build only after its runtime and persistence
  behavior can be tested.
- Add approved email-based account recovery and provider integrations.
- Evaluate ML outputs on representative, consented datasets and review metrics
  with domain owners before operational use.
- Capture and publish screenshots only after sanitizing them or using an
  isolated synthetic demo, and remove tenant data and personal information.

## Documentation

- [Project overview](docs/project_overview.md)
- [System architecture](docs/system_architecture.md)
- [Database design](docs/database_design.md)
- [API documentation](docs/api_documentation.md)
- [ML and AI documentation](docs/ml_and_ai_documentation.md)
- [Testing strategy](docs/testing_strategy.md)
- [Resume project description](docs/resume_project_description.md)
- [Production deployment preparation](docs/production_deployment.md)
- [P2.6 final acceptance report](P2_6_FINAL_ACCEPTANCE_REPORT.md)
- [GitHub release audit](GITHUB_RELEASE_AUDIT.md)
- [GitHub release checklist](GITHUB_RELEASE_CHECKLIST.md)
- [P2.8 screenshot and demo report](P2_8_SCREENSHOT_DEMO_REPORT.md)
- [P2.9 GitHub release report](P2_9_GITHUB_RELEASE_REPORT.md)
