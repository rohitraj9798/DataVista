# Resume project description

## Project title

**DataVista — Multi-Tenant Commerce Analytics and Decision-Support Application**

## Resume bullets

- Built a modular Flask analytics application that validates CSV/XLSX commerce
  data and persists normalized transactions under company-scoped SQLite
  workspaces.
- Implemented tenant-aware ORM query/write controls and composite tenant
  foreign keys for company-owned users, orders, products, imports, and related
  records.
- Developed reusable sales and financial summaries with explicit data
  completeness rules, plus CSV, PDF, and seven-sheet Excel report exports.
- Added chronological forecast evaluation, eligibility-gated churn-risk
  estimates, and a natural-language assistant with validated allowlisted plans
  and a rule-based fallback.
- Created pytest coverage for authentication, tenant isolation, imports,
  financial availability, analytics, reporting, AI fallback, and SQLite backup
  integrity.

These statements describe repository implementation. They do not claim paid
users, business outcomes, production deployment, or measured performance.

## Technical skills demonstrated

Python, Flask, SQLAlchemy, SQLite, pandas, NumPy, scikit-learn, Jinja,
JavaScript, pytest, multi-tenant authorization, composite foreign keys, file
validation, analytics, chronological ML evaluation, Excel/PDF reporting,
backup/recovery design, CSRF, and environment-based configuration.

## Short interview explanation

DataVista is a Flask application that takes commerce transaction files, checks
their structure, and stores normalized rows within a company workspace. The
same tenant-scoped dataset powers dashboards, financial summaries, and
downloadable reports. I focused on safe data boundaries and truthful outputs:
cross-company relationships are constrained, missing cost/discount inputs do
not become zero profit, and forecast/churn results require enough history.
There is an optional language-model planner, but it can only return a
validated analytics plan; application code calculates the answer. The current
implementation uses SQLite and has not been deployed to production.

## Two-minute project pitch

DataVista is a multi-tenant business intelligence prototype for small commerce
datasets. A user registers a company workspace, uploads a CSV or Excel file,
reviews validation feedback, and then explores sales, customers, and product
performance through dashboards and downloadable reports.

The main engineering challenge was keeping the same data safe and consistent
across features. Every imported dataset belongs to a company; application
queries and writes are scoped to that company, while composite foreign keys
prevent relationships from crossing tenant boundaries. Dashboard and report
calculations reuse shared analytics code, and financial metrics remain
unavailable when required cost or discount data is missing.

I also implemented forecasting and a 90-day inactivity-proxy churn model with
chronological evaluation and data eligibility checks. The BI assistant can
optionally call an OpenAI-compatible provider for a constrained JSON plan, but
it never executes generated SQL and has a rule-based fallback. The application
supports SQLite for development and PostgreSQL through Psycopg 3/Alembic for
new empty schemas. Existing SQLite data migration and live deployment are not
implemented, and no production workload validation is claimed.

## Technical interview questions and answers

1. **How is a request assigned to a tenant?**
   The authenticated session identifies the user and company. The app does not
   trust a client-supplied `company_id` to select the tenant.

2. **How is cross-tenant access prevented?**
   ORM select events add company criteria; write hooks verify ownership and
   related entities; composite foreign keys pair `company_id` with referenced
   record IDs.

3. **Why use both application checks and database constraints?**
   Application checks provide request-level scoping and clear errors. Composite
   constraints provide a second integrity barrier if a relationship is
   manipulated or created outside normal ORM paths.

4. **How are uploaded files stored?**
   They are parsed and normalized in memory. Dataset metadata and normalized
   transaction rows are saved in SQLite, but the original upload is not
   retained.

5. **How do financial calculations handle missing inputs?**
   Discounts must be complete for net sales; unit costs must be complete for
   COGS; estimated profit requires both. Missing inputs yield an unavailable
   value rather than a misleading zero.

6. **How do you prevent forecast data leakage?**
   Model selection uses an earlier chronological validation window, then
   reports a later holdout window that was not used for model selection. The
   selected model is refit on available history for future predictions.

7. **What does the churn model predict?**
   It estimates whether a customer has no non-canceled purchase in the next
   90 days. That is an operational proxy, not a verified churn label.

8. **Can the AI assistant execute SQL?**
   No. The optional provider proposes a JSON plan with a fixed set of fields.
   The app validates it against allowlists and computes results through
   application analytics functions.

9. **Why is SQLite the only supported database?**
   Current initialization, tenant migrations, and backup/restore are written
   for SQLite; the migration rejects other dialects. A database driver alone
   does not establish support.

10. **Is the application production-ready?**
    No production deployment or target-workload validation is claimed. SQLite
    limits, operational backup protection, monitoring, staging, and recovery
    need validation before real service use.
