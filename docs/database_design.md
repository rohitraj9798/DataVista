# Database design

## Supported database

DataVista supports SQLite and PostgreSQL. SQLite remains the default for
development and uses the existing initializer, tenant migrations,
foreign-key enforcement, and built-in backup/restore. PostgreSQL uses Psycopg 3
and an Alembic baseline for new empty databases; SQLite migration and backup
code is not used for PostgreSQL. MySQL is not supported.

The PostgreSQL baseline preserves the current ORM table, index, unique,
foreign-key, and check-constraint definitions. It does not migrate SQLite
records, and its initial downgrade is disabled to prevent accidental table
removal. See [database configuration and safe migration
steps](./database.md#postgresql-setup-and-migrations).

## Entity catalog

The following entities are defined in `datavista/models.py`. SQLite maintains
its `schema_migrations` table and PostgreSQL uses Alembic's `alembic_version`
table; neither is an ORM model. Fields shown are the principal identifiers
and business data; consult the models for exact nullability, indexes, and
constraints.

| Table | Ownership | Principal data and purpose |
|---|---|---|
| `companies` | Tenant root | Company name, unique slug, active state, creation time. |
| `users` | `company_id` | Name, globally unique email, password hash, role, active state. |
| `customers` | `company_id` | External/customer identifiers and location fields. |
| `products` | `company_id` | External ID, name, category, price, estimated cost. |
| `sellers` | `company_id` | External seller ID and location fields. |
| `orders` | `company_id` | External ID, customer, order date/status, source timestamps. |
| `order_items` | `company_id` | Order, product, seller, quantity, price, freight, item number. |
| `payments` | `company_id` | Order, sequence, payment type, installments, value. |
| `reviews` | `company_id` | Order, score, title/message, review timestamps. |
| `dataset_imports` | `company_id` | Dataset name/type/status, source filename metadata, record count, quality metadata, synthetic marker. |
| `imported_sales` | `company_id` | Normalized source row, order/customer/product keys, date, location, status, quantity, unit price/cost, discount, shipping, revenue, profit. |
| `company_invites` | `company_id` | Invitee email/role, hashed one-time token, inviting user, expiry and acceptance time. |
| `subscriptions` | `company_id` | Plan/status, optional provider identifiers, billing-period timestamps. |
| `audit_logs` | `company_id` | Optional actor, action/resource identifiers, structured details, creation time. |
| `scheduled_reports` | `company_id` | Dataset, cadence, period, stored report data, creation time. |
| `error_events` | `company_id` | Optional actor, trace ID, route, error type, occurrence time. |
| `auth_rate_limits` | Global operational state | Opaque key hash, attempt window, blocked-until and expiry timestamps. |

The SQLite migration may preserve a legacy singular `user` table in an older
database for compatibility. It is not the current ORM user model. Do not assume
that a local database contains only the tables listed above; inspect a
disposable copy before applying changes.

## Relationships and tenant integrity

The principal relationships are:

```mermaid
erDiagram
    COMPANIES ||--o{ USERS : owns
    COMPANIES ||--o{ CUSTOMERS : owns
    COMPANIES ||--o{ PRODUCTS : owns
    COMPANIES ||--o{ ORDERS : owns
    CUSTOMERS ||--o{ ORDERS : receives
    ORDERS ||--o{ ORDER_ITEMS : contains
    PRODUCTS ||--o{ ORDER_ITEMS : identifies
    SELLERS ||--o{ ORDER_ITEMS : supplies
    ORDERS ||--o{ PAYMENTS : paid_by
    ORDERS ||--o{ REVIEWS : reviewed_by
    COMPANIES ||--o{ DATASET_IMPORTS : owns
    DATASET_IMPORTS ||--o{ IMPORTED_SALES : contains
    USERS ||--o{ COMPANY_INVITES : invites
    USERS ||--o{ AUDIT_LOGS : acts_in
```

Tenant-owned models include a required `company_id`. Relationship constraints
include tenant IDs as well as record IDs, for example
`orders(company_id, customer_id)` → `customers(company_id, id)` and
`order_items(company_id, product_id)` → `products(company_id, id)`. Similar
composite relationships protect order items, payments, reviews, dataset rows,
scheduled reports, invitations, audit logs, and error events. This prevents a
valid record ID from being linked across companies even if IDs are manipulated.

At the ORM layer, `datavista/tenancy.py` applies company filters to ORM reads
and checks new/dirty entities and their related records before flush. The Flask
app enables SQLite foreign-key enforcement on each application connection.
Database migrations also preflight ownership, orphan references, and
cross-tenant relationships before applying the integrity revision.

## Imported data and financial fields

The upload path creates one `dataset_imports` row and normalized
`imported_sales` rows in a database transaction. A rejected import rolls back
its transaction. The original source file is parsed in memory and is not
retained; filename metadata and quality results may be stored.

`revenue` and `profit` are persisted fields on each imported sale, with
`quantity`, `unit_price`, `unit_cost`, and `discount_amount` retained where
provided. Dashboard/report calculations use shared financial completeness rules:

- Gross sales: sum of `quantity × unit_price`.
- Net sales: available only when discount values are present for all selected
  rows; `gross sales - discounts`.
- COGS: available only when unit cost is present for every selected row;
  `sum(quantity × unit_cost)`.
- Estimated profit: available only when both net sales and COGS are complete;
  `net sales - COGS`.

These are estimated operational metrics and are not audited accounting values.
Missing values remain unavailable rather than being presented as zero.

## Initialization and migrations

For a new local database:

```bash
python -m scripts.init_db --no-demo
```

Synthetic data is opt-in:

```bash
python -m scripts.init_db --seed-demo
```

The existing initializer and tenant migration system are SQLite-specific. For
a new empty PostgreSQL database, set `DATABASE_URL_UNPOOLED` to a direct
PostgreSQL URL and run `alembic upgrade head` as a separate migration step;
never run `scripts.init_db` against PostgreSQL. Alembic does not migrate
existing SQLite rows. See [database configuration and safe migration
steps](database.md#postgresql-setup-and-migrations) and
[production deployment](production_deployment.md).

## Backup, restore, and recovery

Create a verified SQLite backup:

```bash
python -m scripts.db_backup backup /protected/path/datavista-backup.sqlite
```

Run an isolated restore drill without replacing the configured database:

```bash
python -m scripts.db_backup drill /protected/path/datavista-backup.sqlite
```

Restoring replaces the configured live database file. Stop web workers and
scheduled jobs first, then explicitly confirm:

```bash
python -m scripts.db_backup restore /protected/path/datavista-backup.sqlite --confirm
```

Backups contain the entire shared multi-tenant database. The utility checks
SQLite integrity and foreign keys, sets restrictive file permissions, and
prints a SHA-256 digest. It does not encrypt backups or provide automatic
off-site replication. Never commit a database, backup, or restore-drill file.
See [production troubleshooting](production_troubleshooting.md) for operational
cautions.
