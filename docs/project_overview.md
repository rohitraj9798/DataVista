# DataVista project overview

DataVista is a Flask-based, multi-tenant analytics prototype for importing
commerce transaction files and presenting sales insights through dashboards,
reports, and data-supported decision tools. This document describes the current
code, not a production deployment or a guarantee of business outcomes.

## Objectives

- Validate and normalize CSV and XLSX uploads into persistent,
  company-scoped records.
- Offer sales, customer, product, and financial summaries using shared
  calculation code.
- Provide report downloads and optional predictive/AI-assisted analysis.
- Enforce tenant boundaries in application queries, writes, and relational
  constraints.
- Show when financial values or model outputs cannot be supported by available
  data.

## Feature inventory

| Feature | Purpose and implementation | Technology | Current limitations |
|---|---|---|---|
| Sales analytics | Date, category, region, and payment-type filters feed dashboards and grouped transaction summaries. Uploaded rows are read through the dataset analytics services. | Flask routes, SQLAlchemy, pandas, Jinja, JavaScript, Chart.js | Results depend on valid, representative source data. Missing calendar dates are not evidence of zero business activity outside the forecasting assumptions. |
| Revenue and profit/loss | Gross sales are derived from quantity × unit price. Net sales require complete discount values. COGS requires unit costs for every included row; estimated profit is net sales minus COGS. The UI/API preserve unavailable values. | `datavista/executive_dashboard.py`, `datavista/financials.py`, `datavista/reporting.py`, pandas | These are estimates, not audited accounting values. Complete discount and cost data is often absent; the Olist sample does not supply these values. |
| Customer analytics | Groups transactions by available customer keys to calculate counts, repeat purchase patterns, and customer summaries. | pandas and the shared dataset analytics layer | Imported customer keys may be missing or inconsistent. The upload workflow does not collect contact details as part of its normalized sales-row schema. |
| Product performance | Aggregates units, orders, sales, and estimated profit by product/category when the corresponding fields are available. | pandas, SQLAlchemy, Chart.js | Product identity and unit counts depend on the imported file. Profit availability follows the completeness rules above. |
| Report exports | Supports report data plus CSV, PDF, and XLSX downloads. The workbook contains Executive Summary, Sales Overview, Monthly Revenue, Product Performance, Customer Analysis, Profit & Loss, and Order Details sheets. | `datavista/reporting.py`, openpyxl, ReportLab | XLSX export excludes synthetic demo datasets. Report contents are limited by the selected dataset and filters; they are not a substitute for accounting records. |
| Customer segmentation | Produces rule/feature-based customer segments from eligible repeat-purchase data. | pandas and scikit-learn components in `datavista/ml_analytics.py` | Segments are descriptive estimates and depend on identified customer keys and sufficient history. They are not validated marketing personas. |
| Churn analysis | A time-ordered logistic-regression estimate for a 90-day no-non-canceled-purchase proxy, compared with a majority-class baseline. Eligibility requires at least 30 identified customers, 20 repeat customers, 365 days of history, multiple usable snapshots, and adequate class variation. | pandas, scikit-learn, Flask JSON API | This proxy is not confirmed churn. It can be ineligible even when the headline minimums are met; dataset limitations and purchase cadence can materially affect results. It is not a customer-contact or retention automation system. |
| Sales forecasting | Forecasts revenue and order volume, and eligible unit/product demand, for 7-, 30-, or 90-day horizons. Daily/weekly/monthly display granularity is supported; candidate baselines are compared chronologically, with a Random Forest considered when enough training data exists. | pandas, NumPy, scikit-learn | Minimum daily history is 90, 180, and 455 days for 7-, 30-, and 90-day horizons. Missing dates are filled with zero, an assumption that may not hold for incomplete capture. Intervals are not a guarantee of calibrated uncertainty. |
| AI Business Intelligence Assistant | Maps supported natural-language questions to an allowlisted analytics plan and computes the result through application functions. Optional remote LLM planning is configurable; rule-based planning is the fallback. | Flask, Python, optional OpenAI-compatible HTTPS endpoint | No arbitrary SQL is generated or executed. Supported metrics and groupings are bounded. The provider receives the user's question and planning instructions; users should not include personal or confidential details in questions. |
| Multi-tenant workspaces | Company IDs scope queries and writes; relationship checks and composite tenant foreign keys prevent cross-company associations. | SQLAlchemy session events, SQLite constraints, `datavista/tenancy.py` | This is application-level isolation on a shared SQLite database, not separate database-per-tenant infrastructure or an independently certified security boundary. |
| Authentication and authorization | Password hashes, login sessions, roles, CSRF, invitation tokens, and database-backed rate limits protect application routes. | Flask, Werkzeug, Flask-WTF, SQLite | Email delivery, password recovery, MFA, SSO, and billing webhooks are not implemented. |
| Backup and recovery | SQLite CLI creates verified database copies, checks integrity/foreign keys, supports a restore drill, and can restore with explicit confirmation. | `scripts/db_backup.py`, SQLite backup API | Backups include all tenants, are not application-encrypted or automatically replicated off-site, and require protected storage. Restore procedures must be tested on a copy before operational use. |

## Repository map

- [`app.py`](../app.py): WSGI/development entry point.
- [`datavista/`](../datavista/): application factory, models, tenant controls,
  analytics, reporting, ML, and database support.
- [`docs/routes.py`](./routes.py): Flask route blueprint (routes are located
  under `docs/` in this repository).
- [`templates/`](../templates/): server-rendered Jinja pages.
- [`static/`](../static/): styles, scripts, and static assets.
- [`scripts/`](../scripts/): database initialization, integrity, and backup
  utilities.
- [`tests/`](../tests/): automated application tests.
- [`docs/`](./): technical and operational documentation.

Continue with the [system architecture](system_architecture.md), [database
design](database_design.md), and [API documentation](api_documentation.md).
