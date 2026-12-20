# DataVista database schema

## Database configuration

`datavista.create_app()` configures Flask-SQLAlchemy from `DATABASE_URL`.
SQLite is the development default (`instance/datavista.db`) and keeps its
existing initializer, tenant migration, and backup/restore tools. PostgreSQL
uses Psycopg 3 and a small SQLAlchemy connection pool. A plain `postgresql://`
or legacy `postgres://` URL is normalized to the Psycopg 3 driver; explicit
PostgreSQL URLs must use `postgresql+psycopg://`.

Alembic is the PostgreSQL-only schema migration framework. It creates the
current schema in an empty PostgreSQL database; the existing SQLite migration
is never used as a PostgreSQL migration. The PostgreSQL initial revision does
not transfer data and deliberately refuses downgrade to avoid dropping tables.
The built-in backup and integrity utilities remain SQLite-only.

Set the runtime `DATABASE_URL` from the process environment or a secret
manager. For Alembic, provide `DATABASE_URL_UNPOOLED` as a direct PostgreSQL
URL; the migration environment rejects non-PostgreSQL URLs and does not load
`.env`. The application uses a one-connection, health-checked pool with no
overflow for PostgreSQL serverless instances. SQLite paths remain configurable
through `DATABASE_URL`, and SQLite foreign-key enforcement remains enabled.
MySQL is not supported. See [production deployment](./production_deployment.md)
for workload and operational limitations.

## Entities and relationships

- **Companies** (`companies`): one isolated workspace per registered business.
- **Users** (`users`): account identity, password hash, company ID, active status, and one of `admin`, `business_owner`, `data_analyst`, or `viewer`; email is unique.
- **Company invites** (`company_invites`): one-time token hash, invited email/role, issuer, expiration, and acceptance time.
- **Subscriptions** (`subscriptions`): one provider-neutral plan/status and optional payment-provider references per company.
- **Customers** (`customers`): company-scoped Olist customer and unique-customer IDs, and location fields.
- **Orders** (`orders`): company-scoped and belongs to a customer; includes Olist status and lifecycle timestamps.
- **Order items** (`order_items`): company-scoped, belongs to an order, and may refer to a product and seller; preserves item number, quantity, price, and freight value.
- **Products** (`products`): company-scoped Olist product ID, category, price, and optional estimated cost.
- **Payments** (`payments`): company-scoped, belongs to an order; supports multiple payment sequence rows.
- **Reviews** (`reviews`): company-scoped, belongs to an order and stores score, comment, and timestamps.
- **Sellers** (`sellers`): company-scoped Olist seller ID and location.
- **Dataset imports** (`dataset_imports`): company-scoped provenance, source type/status, upload filename, data-quality score/report, and imported record count.
- **Imported sales** (`imported_sales`): company-scoped cleaned CSV/Excel transaction lines, each scoped to one dataset import; stores source row, order/customer/product keys, date, category, region, city/state, payment type, quantity, unit prices/costs, optional line discount and shipping fee, derived gross sales/profit, and month/year features.
- **Audit logs** (`audit_logs`): tenant-scoped summaries of important user/system actions.
- **Scheduled reports** (`scheduled_reports`): tenant-scoped snapshots generated for daily, weekly, and monthly periods.
- **Error events** (`error_events`): tenant-scoped route, error class, timestamp, and random trace ID; exception contents are not stored.

Primary keys are integer surrogate keys. Olist IDs are retained as unique external IDs rather than used as database primary keys; the Olist importer prefixes them internally with the target company ID to allow the same public source in multiple workspaces and removes that prefix from report-facing IDs. Foreign keys connect tenant-owned records to their company and business parents. Each uploaded transaction line references its `dataset_imports` record, which keeps separate uploads isolated. ORM reads receive tenant criteria; writes and business relationships are checked against the active company.

```mermaid
erDiagram
    COMPANIES ||--o{ USERS : contains
    COMPANIES ||--o{ CUSTOMERS : owns
    COMPANIES ||--o{ ORDERS : owns
    COMPANIES ||--o{ ORDER_ITEMS : owns
    COMPANIES ||--o{ PRODUCTS : owns
    COMPANIES ||--o{ SELLERS : owns
    COMPANIES ||--o{ PAYMENTS : owns
    COMPANIES ||--o{ REVIEWS : owns
    COMPANIES ||--o{ DATASET_IMPORTS : owns
    COMPANIES ||--o{ IMPORTED_SALES : owns
    COMPANIES ||--o{ COMPANY_INVITES : owns
    COMPANIES ||--o| SUBSCRIPTIONS : billed_by
    COMPANIES ||--o{ AUDIT_LOGS : records
    COMPANIES ||--o{ SCHEDULED_REPORTS : snapshots
    COMPANIES ||--o{ ERROR_EVENTS : monitors
    CUSTOMERS ||--o{ ORDERS : places
    ORDERS ||--o{ ORDER_ITEMS : contains
    PRODUCTS o|--o{ ORDER_ITEMS : identifies
    SELLERS o|--o{ ORDER_ITEMS : fulfills
    ORDERS ||--o{ PAYMENTS : paid_by
    ORDERS ||--o{ REVIEWS : receives
    DATASET_IMPORTS ||--o{ IMPORTED_SALES : contains
    DATASET_IMPORTS ||--o{ SCHEDULED_REPORTS : summarizes
    USERS {
        int id PK
        string name
        string email UK
        string password_hash
        int company_id FK
        string role
        boolean is_active
    }
    COMPANIES {
        int id PK
        string name
        string slug UK
        boolean is_active
    }
    CUSTOMERS {
        int id PK
        int company_id FK
        string external_id UK
        string customer_unique_id
        string city
        string state
        string region
    }
    ORDERS {
        int id PK
        int company_id FK
        string external_id UK
        int customer_id FK
        date order_date
        string status
    }
    ORDER_ITEMS {
        int id PK
        int company_id FK
        int order_id FK
        int product_id FK
        int seller_id FK
        int item_number
        int qty
        float price
        float freight_value
    }
    PRODUCTS {
        int id PK
        int company_id FK
        string external_id UK
        string category
        float price
        float est_cost
    }
    SELLERS {
        int id PK
        int company_id FK
        string external_id UK
        string city
        string state
    }
    PAYMENTS {
        int id PK
        int company_id FK
        int order_id FK
        int sequence
        string payment_type
        float value
    }
    REVIEWS {
        int id PK
        int company_id FK
        string external_id UK
        int order_id FK
        int score
        string message
    }
    DATASET_IMPORTS {
        int id PK
        int company_id FK
        string dataset_name
        string dataset_type
        string status
        float quality_score
        boolean is_synthetic
        int records_imported
    }
    IMPORTED_SALES {
        int id PK
        int company_id FK
        int dataset_import_id FK
        int source_row
        string order_key
        string customer_key
        date order_date
        string product_key
        int quantity
        string payment_type
        float unit_price
        float unit_cost
        float revenue
        float profit
        string order_month
        int order_year
    }
    COMPANY_INVITES {
        int id PK
        int company_id FK
        string email
        string role
        string token_hash UK
        datetime expires_at
        datetime accepted_at
    }
    SUBSCRIPTIONS {
        int id PK
        int company_id FK
        string plan
        string status
        string billing_provider
    }
    AUDIT_LOGS {
        int id PK
        int company_id FK
        int actor_user_id FK
        string action
        string resource_type
        datetime created_at
    }
    SCHEDULED_REPORTS {
        int id PK
        int company_id FK
        int dataset_import_id FK
        string cadence
        date period_start
        date period_end
    }
    ERROR_EVENTS {
        int id PK
        int company_id FK
        int actor_user_id FK
        string trace_id
        string route
        string error_type
    }
```

New registrations create an isolated company, a `business_owner`, and a free trial. Admins can manage company roles; owners/admins can create invites. The SQLite tenant migration records changes in `schema_migrations` and assigns existing rows to `legacy-workspace`; PostgreSQL uses Alembic's `alembic_version` table for its empty-schema baseline. See [SaaS operations and deployment](./saas_operations.md) before upgrading or restoring a production database. Olist source rows represent one product line each, so imported quantity is `1`.

## CSV import and analytics

The authenticated `/data-import` page previews and profiles sales CSV or `.xlsx` files before import. Required fields are `order_id`, `order_date`, `quantity`, `unit_price`, and either `product_id` or `product_name`; optional fields include customer, category, region, city, state, status, payment type, unit cost, discount amount, and shipping fee. Discount and shipping inputs are transaction-line totals. Data is normalized in memory, invalid required rows and exact duplicates are removed, and outliers are detected with the IQR rule but retained. The quality score is based on the proportion of invalid and duplicate rows removed. The request-body cap is 10 MiB locally and 4 MiB on Vercel, with 64 KiB reserved for multipart overhead; the UI reports the resulting per-file limit (about 9.94 MiB locally or 3.94 MiB on Vercel). An optional environment setting can lower, but not raise, those limits. Imports remain limited to 100,000 rows, 50 MiB of uncompressed XLSX content, and 4,096 ZIP entries; invalid, encrypted, or duplicate-entry workbooks are rejected. Uploaded source files are parsed in memory and are not retained.

The `/insights` page computes exploratory, sales, customer-retention, product-ranking, and regional summaries from the selected CSV import. The six interactive `/analytics` views operate on either normalized Olist records or one isolated CSV import; date, category, region, and payment filters affect metrics, charts, tables, and CSV export. The Executive Overview separately reports net sales and estimated profit only when discount amounts and unit costs are complete for all eligible rows; it excludes canceled/returned sales and reports shipping separately. See [business_queries.sql](./business_queries.sql) for 30 read-only normalized-schema business queries targeting PostgreSQL and SQLite 3.25+.

The authenticated `/reports` workspace builds summary, monthly, weekly, customer, product, and geography reports from the same selected non-synthetic database records. Bounded exports are limited to 10,000 source rows for report CSV/PDF and analytics CSV, 5,000 source rows for Excel, and 4 MiB of generated response data. Interactive report generation through `/api/reports/data` is also limited to 10,000 source rows. Requests above that limit return HTTP 413 rather than silently truncating report data. The cap is checked before report date filters, so select a smaller dataset when it is exceeded; changing the date range alone does not bypass it. Analytics CSV can be narrowed with its date and dimension filters; report exports currently scan the selected dataset before applying date filters. CSV/PDF generation and workbook assembly still use request-time memory/CPU, so these bounds do not provide background processing or guarantee capacity for every workload. For Power BI connection queries and the suggested semantic model, see the [Power BI integration guide](./power_bi_integration.md).

The standalone queries in `business_queries.sql` are global examples and do not
include tenant filters. They are not executed by the application; do not expose
them through tenant-facing routes without company scoping or PostgreSQL
row-level security.

## Olist import

Download and extract the public dataset from [Kaggle's Olist dataset page](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce). The importer expects these CSVs:

- `olist_customers_dataset.csv`
- `olist_orders_dataset.csv`
- `olist_order_items_dataset.csv`
- `olist_products_dataset.csv`
- `olist_sellers_dataset.csv`
- `olist_order_payments_dataset.csv`
- `olist_order_reviews_dataset.csv`

The importer reads files locally and does not fetch or redistribute the dataset. Customer state codes are mapped to Brazil's standard macro-regions for the existing regional dashboard. Olist does not include product names, discounts, or product costs in the product CSV; product IDs are used as fallback display names and `est_cost` remains unset. Estimated profit is unavailable when costs or discounts are not recorded. No company revenue, cost, or profit values are invented.

Initialize the dedicated database, start the app with that same `DATABASE_URL`, and register the company before importing:

```bash
DATABASE_URL=sqlite:///olist.db python -m scripts.init_db --no-demo
```

Start the app with the same `DATABASE_URL` and register a company in the browser:

```bash
DATABASE_URL=sqlite:///olist.db python app.py
```

In a second terminal, find the registered company's ID and import into it:

```bash
sqlite3 instance/olist.db 'SELECT id, name FROM companies;'
DATABASE_URL=sqlite:///olist.db python -m scripts.import_olist --company-id COMPANY_ID /path/to/olist/csvs
```

Replace `COMPANY_ID` with the numeric ID returned by the query. The importer validates file presence and foreign-key references, runs in a transaction, and records Olist provenance with `is_synthetic = false`. It refuses to import into a target workspace that already contains business data. Olist identifiers are namespaced per company internally and normalized in report output.

## Initialization and synthetic fallback

```bash
python -m scripts.init_db
```

Initialization creates missing tables, applies compatibility changes, and applies the versioned SaaS tenant migration. Startup demo seeding is controlled by `SEED_DEMO_DATA`; set it to `true` to insert deterministic synthetic sample records only when the database is empty. The sample source is recorded as synthetic under a separate demo workspace. The supplied `.env.example` sets `SEED_DEMO_DATA=false`. Use `python -m scripts.init_db --no-demo` to initialize schema only.

The Phase 0 `user` table is retained; when `users` is empty, initialization
copies its accounts and creates one `copied` mapping per account in
`legacy_user_reconciliation` in the same SQLite transaction. Existing users
and business rows are assigned to `legacy-workspace`, not exposed to newly
registered companies. Subsequent initializations validate those mappings and
leave account fields unchanged.

An older database with rows in both `user` and `users` but no mapping evidence
is ambiguous. Initialization stops before changing account data; it does not
infer prior copying from matching IDs, emails, hashes, or profiles. Back up the
database, inspect both account tables, then explicitly create the mapping
schema:

```bash
python -m scripts.init_db --prepare-legacy-user-reconciliation
```

That command requires both tables and creates only the mapping table and its
schema revision. It does not create, copy, merge, or modify accounts. After
reviewing each legacy account and its intended active account, insert one
mapping per source account. Run all mapping inserts in one SQLite transaction
after confirming the reviewed source/target pairs:

```sql
PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

INSERT INTO legacy_user_reconciliation
    (source_table, source_user_id, target_user_id, resolution_state, migration_revision)
VALUES
    ('user', 17, 42, 'manually_reconciled', 'operator-approved-change-id');

-- Repeat the INSERT for every reviewed legacy account, then verify:
SELECT COUNT(*) AS unmapped_source_accounts
FROM "user" AS source
LEFT JOIN legacy_user_reconciliation AS mapping
  ON mapping.source_table = 'user'
 AND mapping.source_user_id = source.id
WHERE mapping.source_user_id IS NULL;

SELECT COUNT(*) AS stale_mappings
FROM legacy_user_reconciliation AS mapping
LEFT JOIN "user" AS source
  ON source.id = mapping.source_user_id
WHERE mapping.source_table = 'user'
  AND source.id IS NULL;

SELECT target_user_id, COUNT(*)
FROM legacy_user_reconciliation
GROUP BY target_user_id
HAVING COUNT(*) > 1;

PRAGMA foreign_key_check;
```

Use the reviewed target ID; never assume that equal IDs or email addresses
prove identity. The primary key prevents duplicate source mappings, a unique
constraint prevents multiple legacy accounts mapping to one active account,
and a foreign key requires the target account to exist. Confirm every `user`
row is explicitly mapped, the stale-mapping query returns zero, the duplicate
target query returns no rows, and `PRAGMA foreign_key_check` returns no rows.
Run `COMMIT` only after all checks pass; otherwise run `ROLLBACK`. Then rerun
`python -m scripts.init_db --no-demo`. The legacy table and rows remain
untouched. Accounts that need to be newly copied rather than mapped to an
existing account require a separately reviewed operator procedure; startup
does not perform that decision automatically.

PostgreSQL Alembic creates the same mapping schema for parity but does not copy
legacy accounts. See [SaaS operations and deployment](./saas_operations.md)
for migration, backup/restore, scheduled report, and billing provider
limitations.

## PostgreSQL setup and migrations

Use PostgreSQL only for a new empty database until a separately reviewed
SQLite-to-PostgreSQL data-transfer procedure exists. Configure:

- `DATABASE_URL`: application runtime URL. For Neon, use the pooled endpoint;
  the SQLAlchemy URL should use `postgresql+psycopg://`.
- `DATABASE_URL_UNPOOLED`: direct endpoint used only by Alembic migrations and
  future PostgreSQL backup/restore operations.
- `SECRET_KEY`: generated and stored in the deployment secret manager.
- `DATAVISTA_ENV=production`, `FLASK_DEBUG=false`, and
  `SEED_DEMO_DATA=false` for production.

Install the hash-locked dependencies, then run `alembic upgrade head` as a
separate release step against the intended empty PostgreSQL database. Do not
run `python -m scripts.init_db` against PostgreSQL: that initializer is
SQLite-only and now refuses non-SQLite databases before creating tables.
Alembic never reads `.env`; set `DATABASE_URL_UNPOOLED` explicitly. The initial
revision creates the 17 ORM tables, their indexes, foreign keys, unique
constraints, and checks. It creates schema only, not rows. Its downgrade is
disabled; recover from a verified backup rather than dropping the schema.

The application stores datetimes as naive UTC, preserving the existing SQLite
behavior. `UTCDateTime` converts timezone-aware values to UTC before removing
the timezone for storage; reads remain naive UTC. JSON columns use SQLAlchemy's
portable JSON type. PostgreSQL integer primary keys use database-generated
sequences. If a future data transfer inserts explicit IDs, synchronize each
sequence to its table's maximum ID before allowing normal inserts.

Safe SQLite-to-PostgreSQL migration requires a separately approved procedure:

1. Keep the original SQLite database unchanged and make a verified backup.
2. Create an isolated empty PostgreSQL test database; apply Alembic there.
3. Implement and review a transaction-based transfer script that preserves
   company IDs and relationships without weakening tenant constraints.
4. Transfer only an approved copy; normalize timestamps to UTC and preserve
   JSON values, then reset all affected identity sequences.
5. Compare per-table counts, foreign-key and tenant ownership checks, and
   representative synthetic analytics before considering cutover.
6. Back up PostgreSQL, freeze SQLite writes, obtain explicit cutover approval,
   and retain the original SQLite copy for rollback. Reconcile any PostgreSQL
   writes before switching back.

No SQLite-to-PostgreSQL transfer script or PostgreSQL backup utility is
currently provided. Do not use real customer data in compatibility tests.

## Inspect the database

```bash
sqlite3 instance/datavista.db '.tables'
sqlite3 instance/datavista.db '.schema orders'
sqlite3 instance/datavista.db 'SELECT dataset_name, is_synthetic, records_imported FROM dataset_imports;'
python -m scripts.tenant_integrity
```

`scripts.tenant_integrity` reports aggregate tenant ownership, orphan, cross-company, constraint, index, and migration-history findings using a read-only SQLite connection. It does not print row contents or assign ownership. SQLite backups created or restored by `scripts.db_backup` are accepted only when both `integrity_check` and `foreign_key_check` pass.

For a custom SQLite URL such as `sqlite:///olist.db`, inspect `instance/olist.db`. MySQL clients may inspect an independently managed MySQL server, but DataVista's current migration and backup tooling do not support using it as the application database.
