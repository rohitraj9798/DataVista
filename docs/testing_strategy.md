# Testing strategy

DataVista uses pytest for automated regression tests. Tests should use isolated
test configuration and database fixtures; do not point test commands at a
developer, staging, or production database.

## Test areas

| Area | Expected evidence |
|---|---|
| Application configuration | Production secret validation, debug/demo defaults, cookie/CSRF settings, and safe error behavior. |
| Authentication | Registration/login/logout, roles, invitations, rate limits, and CSRF behavior. |
| Tenant isolation | Two-company fixtures verify read/write separation, tenant-owned dataset selection, and relationship boundaries. |
| Database integrity | SQLite foreign-key enforcement, migrations, constraints, orphan/cross-tenant preflight, and backup integrity checks. |
| Imports | Valid and invalid CSV/XLSX input, required fields, limits, normalization, transaction rollback, and authenticated-company ownership. |
| Analytics and finances | Dashboard data and independent fixture calculations, including missing costs/discounts and unavailable values. |
| Exports | Tenant-scoped report generation, file content, worksheet structure, and formula-injection handling where applicable. |
| Forecasting and churn | Baselines, chronological selection/holdout, eligibility thresholds, missing dates, zero values, uncertainty behavior, and insufficient-history output. |
| AI assistant | Plan allowlist validation, rule fallback, provider failure handling, unsupported/missing data, and no arbitrary SQL execution. |
| UI routes | Authenticated page/API access and expected status/error responses. |

## Run the suite

From the project root:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

For repeat validation in an already prepared environment:

```bash
venv/bin/python -m pytest -q
```

Do not use `pytest --ignore`, `--continue-on-collection-errors`, or other
options that hide failures. A test is not a pass unless the command completes
and reports it as passing.

## Focused test runs

Select test files by their current names in `tests/` when debugging a specific
area. The complete suite is the regression gate because tenant checks,
database event listeners, and common analytics services are shared across
features. Avoid assuming that a focused result proves unrelated modules.

## Manual UI and browser checks

Automated pytest results do not prove responsive layout, visual accessibility,
browser console cleanliness, CDN availability, or real-device behavior. For
those checks, record browser/tool, page, viewport, outcome, and any console
errors. No browser run should be reported unless it was actually executed.

## Data and environment safety

- Keep test databases and generated exports in isolated temporary locations.
- Use synthetic fixtures, never real customer data, in security tests or
  screenshots.
- Do not run restore tests against the configured application database; use
  the isolated restore-drill command on a disposable backup copy.
- Do not interpret passing unit/integration tests as production readiness,
  capacity, provider compliance, or deployment validation.
