# P2.6 — DataVista Final Acceptance & Release Audit

## Verdict: PASS WITH LIMITATIONS

The acceptance checks below passed using synthetic data and isolated databases. No release-blocking defect was confirmed, and no application code or production data was changed. This is not a production-readiness or deployment sign-off.

## Scope and safety

- Reviewed the application entry point and factory, route handlers, analytics/reporting and ML/AI services, test modules, environment example, README, documentation, and ignore rules.
- Ran the browser journey against an isolated Flask process using an in-memory SQLite database. Test commands explicitly set `DATABASE_URL=sqlite://`, `DATAVISTA_ENV=test`, and `SEED_DEMO_DATA=false`.
- Used only synthetic company and order data. No external LLM provider was configured.
- The local `instance/datavista.db` and `instance/datavista.sqbpro` were found by filename only. Their contents were not opened, queried, changed, or used by the tests.
- No application code, test, database, or deployment configuration was changed. This report is the only file created for P2.6.

## Feature-by-feature acceptance

| # | Feature/workflow | Result | Evidence |
|---|---|---|---|
| 1 | Application startup and health | PASS | Isolated Flask app started; health endpoint returned HTTP 200. Test imports were run with an in-memory database URL. |
| 2 | Registration and company/workspace creation | PASS | Browser registration created a synthetic workspace; the app confirmed account creation. Automated registration/tenant tests passed. |
| 3 | Login, logout, and protected routes | PASS | Browser login succeeded. After logout, `/dashboard` redirected to login. Protected dashboard/API behavior is also tested automatically. |
| 4 | CSV preview and upload | PASS | Browser preview returned HTTP 200 with 3 cleaned rows, 0 invalid/duplicate rows, and 100% quality; import returned HTTP 201 and imported 3 rows. A separate missing-cost CSV imported successfully. |
| 5 | Excel processing and tenant persistence | PASS | Automated XLSX tests cover normalization, tenant assignment, persisted rows, and discount-aware estimates. |
| 6 | Dashboard and KPI calculations | PASS | On settled rendering, the browser showed ₹125 revenue, ₹45 estimated profit, ₹10 estimated loss, 3 total orders (2 with realized sales), 2 customers, ₹63 displayed AOV, and 36% estimated margin. These match the API and manual reconciliation below. |
| 7 | Revenue, COGS, profit/loss, and missing-cost handling | PASS | Browser/API results reconciled to the synthetic fixture. A missing-cost dataset reported COGS, profit, loss, and margin as unavailable (`null` in the API), not zero. |
| 8 | Product analytics | PASS | Synthetic analytics returned the two eligible products and their expected revenue/units. Dashboard product rows showed ₹95/₹55 estimated profit and ₹30/−₹10 estimated profit. |
| 9 | Customer analytics | PASS | Synthetic analytics identified 2 eligible customers, 0 repeat customers, and excluded the canceled order from sales totals. |
| 10 | Monthly and yearly reporting | PASS | Monthly and yearly summary requests returned HTTP 200 and reconciled gross revenue ₹130, discounts ₹5, net revenue ₹125, and estimated profit ₹45. |
| 11 | CSV, PDF, and Excel exports | PASS | Browser export endpoints returned CSV and XLSX successfully. Automated tests verify PDF output, workbook sheets and financial values, formula-safe CSV output, authorization, and tenant scoping. |
| 12 | Churn analysis | PASS WITH LIMITATIONS | The small browser dataset correctly returned an insufficient-history/representativeness result with no customer predictions. Automated tests cover both eligible synthetic fixtures and fail-closed cases. |
| 13 | Sales forecasting | PASS WITH LIMITATIONS | The small browser dataset correctly withheld forecasts for insufficient history. Automated tests cover eligible forecasts, validation windows, data leakage protections, and insufficient-history behavior. |
| 14 | AI Business Intelligence Assistant | PASS | Browser question submission worked with the rule-based fallback. Gross-revenue question returned the data-backed value; missing-cost profit question explicitly returned “Unavailable.” No LLM key was configured. |
| 15 | Tenant isolation and authorization | PASS | Two-company automated tests cover cross-tenant API/report access, write attempts, upload ownership, role checks, and cross-company relationships. |
| 16 | Backup and restore | PASS | Automated isolated backup/restore tests verify integrity, foreign keys, tenant schema, and restore drills. No live or local database restore was performed. |
| 17 | UI, navigation, and responsive behavior | PASS WITH LIMITATIONS | Main application routes returned HTTP 200 at mobile width. Dashboard, products, and reports were checked at 1440, 1024, 768, and 390 px with no horizontal overflow. Registration, import, AI question, mobile navigation, settings dialog, and logout were exercised. No console/page errors were observed in the checked browser runs. |

### Forecast and churn interpretation

These are eligibility-gated analytical outputs, not guaranteed predictions. The browser fixture was intentionally small, so the app withheld model outputs. Automated eligible-fixture tests demonstrate the implemented paths, but do not establish real-world model quality.

## Financial reconciliation

Synthetic orders used in the browser acceptance:

| Order | Status | Gross | Discount | Net | COGS | Estimated profit |
|---|---|---:|---:|---:|---:|---:|
| 1: quantity 2 × ₹50, unit cost ₹20 | Delivered | ₹100 | ₹5 | ₹95 | ₹40 | ₹55 |
| 2: quantity 1 × ₹30, unit cost ₹40 | Delivered | ₹30 | ₹0 | ₹30 | ₹40 | −₹10 |
| 3: ₹999 | Canceled | Excluded from realized totals | — | — | — | — |
| **Eligible totals** | | **₹130** | **₹5** | **₹125** | **₹80** | **₹45** |

- Estimated loss: ₹10 (absolute value of the one loss-making eligible order).
- Estimated margin: ₹45 / ₹125 = **36%**.
- Orders: 3 total, 2 with realized sales; eligible customers: 2.
- Dashboard AOV: ₹125 / 2 = **₹62.50** (displayed as ₹63).
- Report AOV: ₹130 / 2 = **₹65.00**. Reporting explicitly defines its AOV as gross revenue divided by distinct non-canceled orders; dashboard AOV uses net sales. Compare these metrics on their stated bases.
- Missing-cost fixture: gross/net revenue ₹50; COGS, profit, loss, and margin remained unavailable in API and UI.

The calculation sources are [executive_dashboard.py](datavista/executive_dashboard.py) and [reporting.py](datavista/reporting.py); focused and full-suite tests passed.

## Security acceptance

Focused security/regression modules: **65 passed in 8.74s**. Full suite: **123 passed in 21.90s**.

Automated evidence includes:

- Authentication, CSRF, rate limits, and protected-route behavior.
- Two-company data isolation for reads, writes, report exports, and APIs.
- Tenant-bound CSV/XLSX imports and cross-company relationship rejection.
- SQLite foreign-key enforcement and integrity checks.
- Cross-tenant CSV, PDF, and XLSX report access protection.
- Prompt/plan validation, rejection of untrusted LLM SQL, and fallback behavior.
- Backup integrity, foreign-key validation, and isolated restore drills.

Manual browser evidence includes registration/login/logout, protected dashboard redirect after logout, successful CSRF-protected form submissions, and rule-based AI responses with no external provider configured.

No confirmed security vulnerability or release-blocking security defect was found in the acceptance scope. This is not a substitute for an independent penetration test or production infrastructure review.

## Browser and UI evidence

- Tested at 1440, 1024, 768, and 390 px. The selected dashboard, products, and reports pages had no horizontal overflow at those widths; the main routes also loaded at 390 px.
- The mobile navigation opened and exposed its expanded state. The settings dialog opened and closed. Registration, login, CSV import, AI question submission, and logout completed.
- Empty-data and insufficient-history states were visible. Missing costs remained clearly unavailable.
- Dashboard count-up values were sampled once during animation and were partial; after waiting for the animation to settle, the UI matched the API figures above. No persistent mismatch was observed.
- No screenshots are present in the repository; no screenshot assets were generated for this audit.
- Browser verification was targeted, not exhaustive: not every control, chart interaction, or UI state on every route was manually exercised.

## GitHub readiness

- The workspace has no Git repository metadata, so tracked/untracked status cannot be assessed. No repository was initialized and no commit or push was made.
- [.gitignore](.gitignore) excludes `instance/`, `.env` files (while allowing `.env.example`), SQLite/database files, backups, logs, temporary files, and Python caches.
- [`.env.example`](.env.example) contains blank secret/API-key values and local-only settings. It is suitable as a template, not as production configuration.
- `instance/datavista.db` and `instance/datavista.sqbpro` exist locally and match ignore patterns. Do not publish them; do not stage real database files or backups.
- No project screenshots were found (the project favicon is not a screenshot). The README correctly says screenshots are absent.
- Project, architecture, database, API, ML/AI, testing, resume, deployment, and prior phase documentation are present, including [project_overview.md](docs/project_overview.md), [system_architecture.md](docs/system_architecture.md), [database_design.md](docs/database_design.md), [api_documentation.md](docs/api_documentation.md), [ml_and_ai_documentation.md](docs/ml_and_ai_documentation.md), and [testing_strategy.md](docs/testing_strategy.md).
- Before publishing, verify `.env`, local databases, generated exports, and backups remain excluded; add only genuine, sanitized screenshots if desired.

## Limitations and remaining risks

- No staging or production deployment, external database, TLS/reverse proxy, target hosting, load test, or operational monitoring was tested.
- SQLite is the currently supported application database. Capacity, write contention, and multi-worker behavior are not validated for a production workload.
- The LLM provider was not configured; only the rule-based fallback was tested in the browser. Provider availability, external privacy terms, and live timeout behavior were not validated.
- Backup/restore was tested only with temporary isolated databases. Backup encryption, off-site replication, and a live recovery procedure remain operational responsibilities.
- Churn/forecast model quality was not assessed against real, representative data. Outputs are estimates and are withheld when eligibility checks fail.
- XLSX/PDF generation and workbook contents were verified through automated tests; browser interaction focused on CSV upload and CSV/XLSX export requests, not a complete manual download review of every format.
- No confirmed application bug remains from the checks performed. The scope does not establish production readiness.

## Safe rerun commands

The completed run used an ephemeral test-only session key, omitted here.
`DATAVISTA_ENV=test` lets the application generate its own temporary key.
Run from the project root with the local virtual environment:

```bash
DATAVISTA_ENV=test DATABASE_URL=sqlite:// SEED_DEMO_DATA=false FLASK_DEBUG=false \
  venv/bin/python -m pytest -q tests/test_saas.py tests/test_auth.py tests/test_auth_hardening.py \
  tests/test_tenant_integrity.py tests/test_intelligence.py tests/test_backup_operations.py

DATAVISTA_ENV=test DATABASE_URL=sqlite:// SEED_DEMO_DATA=false FLASK_DEBUG=false \
  venv/bin/python -m pytest -q
```

Final verdict: **PASS WITH LIMITATIONS**. Automated and targeted browser acceptance passed with synthetic data; production, staging, operational, and model-quality validation remain outstanding.
