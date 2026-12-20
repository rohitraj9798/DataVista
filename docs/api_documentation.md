# API documentation

This is a route inventory based on the Flask blueprint in `docs/routes.py`.
There is no generated OpenAPI specification in the repository. JSON response
fields may evolve with the application; consult the route implementation and
tests when integrating a client.

## Authentication and request conventions

- Browser pages and data APIs use the authenticated Flask session.
- Except for health, registration/login, and token-based invitation acceptance,
  application data routes require an authenticated user.
- Dataset and company ownership comes from the authenticated session; clients
  must not send a `company_id` to choose a tenant.
- State-changing browser requests must include a valid CSRF token. Use the
  token rendered by the application for form or API submissions.
- APIs return JSON for validation and authorization errors. A missing,
  incomplete, synthetic, or cross-tenant dataset is not a successful data
  result.
- Routes marked “role-gated” require the listed company role in addition to
  authentication.

## Public and account endpoints

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Lightweight database-backed health check. |
| `GET` | `/` | Public | Application landing/redirect route. |
| `GET`, `POST` | `/register` | Public form | Create an account and company workspace, subject to registration throttling. |
| `GET`, `POST` | `/login` | Public form | Authenticate an account, subject to login throttling. |
| `POST` | `/logout` | Authenticated + CSRF | End the current session. |
| `POST` | `/api/company/invites/accept` | One-time invite token + CSRF | Accept a valid company invitation; does not use a client-supplied tenant ID. |
| `GET` | `/api/me` | Authenticated | Return the current user's basic profile and role. |

## Application pages

All pages below require an authenticated session unless otherwise noted.

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/dashboard` | Authenticated | Main dashboard. |
| `GET` | `/data-import` | Authenticated | Import workflow. |
| `GET` | `/insights` | Authenticated | Product/business insights. |
| `GET` | `/analytics` | Authenticated | Analytics overview. |
| `GET` | `/analytics/<section>` | Authenticated | Analytics sub-section. |
| `GET` | `/reports` | Authenticated | Report selection and download UI. |
| `GET` | `/intelligence` | Authenticated | Business Intelligence Assistant UI. |
| `GET` | `/machine-learning` | Authenticated | Forecast/churn UI. |
| `GET` | `/operations` | Admin | Operational status UI. |

## Data imports and analytics

| Method | Path | Access | Purpose |
|---|---|---|---|
| `POST` | `/api/uploads/initiate` | Role-gated: admin, business_owner, data_analyst + CSRF | Validate early metadata, create a tenant-scoped upload record, and return a short-lived signed PUT URL. |
| `POST` | `/api/uploads/validate` | Role-gated: admin, business_owner, data_analyst + CSRF | Accept only `upload_id`; verify actual size and contents, checksum, and return a parser-generated preview. |
| `POST` | `/api/uploads/complete` | Role-gated: admin, business_owner, data_analyst + CSRF | Accept only `upload_id`; revalidate, transactionally import once, then delete the temporary object. |
| `POST` | `/api/datasets/preview` | Role-gated: admin, business_owner, data_analyst | Validate and preview a supported upload without persisting its transaction rows. |
| `POST` | `/api/datasets/import` | Role-gated: admin, business_owner, data_analyst | Validate and persist normalized rows, assigned to the authenticated company. |
| `GET` | `/api/datasets/imports` | Authenticated | List the current company's recent import metadata. |
| `GET` | `/api/datasets/imports/<dataset_import_id>/analytics` | Authenticated, tenant-owned dataset | Return dataset profiling/analytics. |
| `GET` | `/api/overview?dataset_id=…` | Authenticated, tenant-owned dataset | Return overview data; `start`, `end`, and `granularity` may be supplied. |
| `GET` | `/api/analytics/data?dataset_id=…` | Authenticated, tenant-owned dataset | Return filtered analytics; optional filters include `start`, `end`, `category`, `region`, and `payment_type`. |
| `GET` | `/api/analytics/export.csv?dataset_id=…` | Authenticated, tenant-owned dataset | Download the filtered transaction export. |

The R2 workflow uses JSON initiation metadata (`filename`, `content_type`, and
`size_bytes`), a direct browser `PUT`, then JSON `{ "upload_id": "…" }` calls
to validate and complete. The object key and bucket are server-controlled.
Declared size is only an early check. Completion performs a bounded download,
computes SHA-256, runs the existing CSV/XLSX parser, and commits the dataset,
rows, and `delete_pending` state together. Completion retries return the same
dataset. Original objects are deleted after commit; failed deletion remains
eligible for cleanup. The multipart routes remain for local development and
are disabled on Vercel Preview/Production.

The Cloudflare R2 bucket must remain private. Configure bucket CORS with exact
application origins and only the required `PUT` method and `Content-Type`
header; CORS is not authorization. A presigned URL is a short-lived bearer
credential: anyone holding it can perform its signed operation until it
expires, so do not log, persist in browser storage, or share it. The URL TTL is
at most 300 seconds. See [production environment variables](production_environment_variables.md)
for configuration and [cleanup operations](production_deployment.md#temporary-upload-cleanup).

## Reports

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/reports/data` | Authenticated, tenant-owned completed dataset | Return structured report data. |
| `GET` | `/api/reports/export.csv` | Authenticated, tenant-owned completed dataset | Download CSV report. |
| `GET` | `/api/reports/export.pdf` | Authenticated, tenant-owned completed dataset | Download PDF report. |
| `GET` | `/api/reports/export.xlsx` | Authenticated, tenant-owned completed non-synthetic dataset | Download formatted Excel report. |

Report parameters are read from the query string, including dataset/report
selection and applicable period filters. The route validates the requested
dataset against the current tenant before generating content.

## Forecast, customer intelligence, and AI

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/ml/forecast?dataset_id=…&horizon=…&granularity=…` | Authenticated, tenant-owned dataset | Forecast revenue/orders and eligible product demand. `horizon` is `7`, `30`, or `90`; `granularity` is `daily`, `weekly`, or `monthly`. |
| `GET` | `/api/ml/segments?dataset_id=…` | Authenticated, tenant-owned dataset | Return customer segments where data permits. |
| `GET` | `/api/ml/churn?dataset_id=…` | Authenticated, tenant-owned dataset | Return churn-proxy eligibility/evaluation and risk estimates when eligible. |
| `POST` | `/api/ml/simulate` | Authenticated, tenant-owned dataset | Run a bounded what-if scenario using `dataset_id`, `growth_percent`, `discount_percent`, and `marketing_budget`. |
| `GET` | `/api/intelligence/health?dataset_id=…` | Authenticated, tenant-owned dataset | Return a data-derived business health summary. |
| `GET` | `/api/intelligence/alerts?dataset_id=…` | Authenticated, tenant-owned dataset | Return data-supported business alerts. |
| `POST` | `/api/intelligence/ask` | Authenticated, tenant-owned dataset | Ask one business question; JSON body requires `dataset_id` and `question` (1–500 characters). |

Question plans and simulation inputs are validated. The LLM integration does
not execute generated SQL. Results distinguish estimates/forecasts from actuals
and can return explicit eligibility or availability reasons.

## Company and administration APIs

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/company` | Authenticated | Return the current company and its subscription metadata/usage. |
| `POST` | `/api/company/invites` | Role-gated: admin, business_owner | Create a one-time invitation for the current company. |
| `GET` | `/api/admin/users` | Admin | List users visible to the administrator's company. |
| `PATCH` | `/api/admin/users/<user_id>/role` | Admin | Change a company user's role, subject to the at-least-one-admin rule. |
| `GET` | `/api/admin/operations` | Admin | Return operational status and recent error metadata. |
| `GET` | `/api/admin/audit?limit=…` | Admin | Return a bounded number of audit events. `limit` is 1–100. |

## Response and error notes

- Common client errors include `400` for invalid input, `401`/login redirect for
  unauthenticated requests, `403` for missing role/CSRF authorization,
  `404` for unavailable or non-owned resources, `409` for conflicts, `429` for
  rate limits, and `503` for unavailable health dependencies.
- Tenant-owned resources are resolved through the active company scope; using
  another company's numeric ID does not authorize access.
- Do not rely on error text as a stable API contract. Do not log passwords,
  session cookies, invitation tokens, LLM keys, or uploaded customer data.
- The health endpoint is a lightweight check, not a full readiness probe.
