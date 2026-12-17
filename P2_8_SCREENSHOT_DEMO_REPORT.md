# P2.8 - Professional Screenshot and Demo Preparation Report

## Purpose

This report prepares DataVista for a professional portfolio demonstration without
changing application behavior or using real customer data. P2.7 release audit,
P2.6 acceptance evidence, and P2.2 UI/UX evidence were reviewed before browser
verification.

## Safety and environment

- Browser verification used an isolated Flask process with `DATABASE_URL=sqlite://`.
- Synthetic demo seeding was enabled only in the isolated process.
- A synthetic account and synthetic 3-row CSV were used.
- No local `instance/datavista.db` or `instance/datavista.sqbpro` content was
  opened, queried, copied, or changed.
- No external LLM provider or API key was configured.
- The full isolated test suite was rerun successfully:
  `123 passed in 21.85s`.
- No Git operations, publication, deployment, or application-code changes were
  performed.

## Recommended demo screens

The 8 most valuable screens for a concise portfolio demo are:

1. Public landing page
2. Registration and login pages
3. Dashboard overview with a connected synthetic dataset
4. Data import preview and profile
5. Analytics/insights dashboard
6. Business Intelligence Assistant
7. Reporting workspace
8. Machine-learning and simulation workspace

## Verification results

### Screens verified

| # | Screen | Verification |
|---|---|---|
| 1 | Landing page | `/` rendered the public marketing experience at desktop size. Navigation and theme controls were present. |
| 2 | Registration and login | A synthetic workspace and synthetic placeholder account were created and signed in successfully in the isolated process. |
| 3 | Dashboard | `/dashboard` loaded with synthetic data. After KPI count-up animation settled, realized revenue was ₹125, estimated profit ₹45, estimated loss ₹10, 3 total orders, 2 customers, ₹63 AOV, and 36% margin. |
| 4 | Data import | `/data-import` previewed a synthetic 3-row CSV with 100% quality, 0 invalid rows, and 0 duplicates, then imported it successfully. |
| 5 | Analytics/insights | `/insights` and `/analytics/sales` loaded the synthetic CSV and showed the demo-backed product and sales context. |
| 6 | Business Intelligence Assistant | `/intelligence` loaded the synthetic dataset; rule-based question handling, business health, and alerts were exercised with no external provider. |
| 7 | Reports | `/reports` generated a ready business-summary view for 2025-01-15 through 2025-03-15 and exposed CSV, Excel, and PDF export controls. |
| 8 | ML/simulation | `/machine-learning` loaded and clearly withheld forecast results because the synthetic history was too short. |

The dashboard was also checked at 390 x 844 CSS pixels. It had no
document-level horizontal overflow, and the mobile navigation button was present.

### Screens requiring fixes

No confirmed broken or missing UI element was found in the exercised screens.

The following capture caveat is a timing issue, not a confirmed code defect:

- Dashboard KPI values animate from zero. Capture only after the count-up
  animation settles (allow about 3 seconds). P2.6 also identified this behavior
  and P2.8 observed partial values before settlement.

Additional dataset-specific presentation limitations:

- The 3-row synthetic fixture is too short for forecasting, so unavailable
  forecast states should be captured as an honest limitation rather than
  presented as a model success.
- The synthetic fixture has no city/state fields, so geographic city/state
  sections may remain unavailable.
- Synthetic customer and order identifiers are clearly synthetic and should not
  be shared as real product or customer examples.

## Recommended screenshot capture sequence

Capture in this order to tell a coherent story:

1. Desktop landing page at the top of the page.
2. Desktop registration or login page with no entered credentials.
3. Desktop dashboard overview after the synthetic data is connected and KPI
   animation has settled.
4. Desktop import preview with the synthetic filename and 100% quality state
   visible.
5. Desktop analytics/sales view with the synthetic dataset selected.
6. Desktop Business Intelligence Assistant with a data-backed rule-based
   question and response.
7. Desktop reports summary with the synthetic dataset and report period visible.
8. Desktop machine-learning workspace showing an explicit insufficient-history
   state.

Optional portfolio evidence:

9. Mobile landing page at 390 x 844, with the mobile navigation expanded only if
   it is visually clean.
10. Mobile dashboard at 390 x 844 after values settle.

Do not capture browser profile names, account menus, address bars containing
paths or tokens, secrets, real email addresses, personal names, or generated
export file names that reveal private data.

## Recommended dimensions

### Desktop

- Primary capture: `1440 x 900`
- Alternative wide portfolio banner: `1280 x 720`
- Responsive validation: `1024 x 768`
- Existing P2.2/P2.6 evidence covers 768 px, but P2.8 should capture the
  primary portfolio screens at 1440 x 900.

### Mobile

- Primary capture: `390 x 844` (modern portrait viewport)
- Alternate compact validation: `375 x 812`
- Capture one authenticated screen and, optionally, the landing/mobile menu.

Keep the browser viewport free of zoom or hidden extension UI. Capture the
application surface only or include a narrow, neutral browser frame consistently.

## Screenshot safety checklist

Before retaining or publishing an image:

- Use synthetic data only.
- Confirm no password or token is visible.
- Confirm no real name, email, company, address, order, or customer identifier
  appears.
- Confirm any synthetic or demo label remains visible where it adds context.
- Confirm chart and KPI values have settled.
- Confirm URLs shown do not expose secrets or private IDs.
- Inspect the exported image at 100% and after scaling.
- Verify no browser extensions, devtools, autocomplete, cookies, or notifications
  are visible.
- Record viewport dimensions and synthetic fixture provenance in a private
  capture log; do not add fabricated metrics to release text.

## Recommended 3-5 minute demonstration flow

1. **0:00-0:35 - Problem and scope**
   Introduce DataVista as a tenant-aware commerce analytics and decision-support
   portfolio prototype. State that it is not deployed and that predictions and
   financial estimates are not guarantees.

2. **0:35-1:10 - Landing and workspace**
   Show the landing page, then sign in to the synthetic workspace. Use a
   `.invalid` placeholder account or demonstrate without exposing credentials.

3. **1:10-1:55 - Import and provenance**
   Show the synthetic CSV preview, quality score, profile, and import history.
   Explain that source files are processed in memory and metrics are derived
   from the selected dataset.

4. **1:55-2:40 - Dashboard and analytics**
   Wait for the KPI animation, then show revenue, cost, profit/loss, product,
   and location context. Explain canceled-order and missing-data behavior.

5. **2:40-3:20 - AI and reports**
   Ask one simple rule-based data question such as "What was the gross revenue?"
   Then show the business-summary report and export controls.

6. **3:20-4:10 - ML limits**
   Open the ML/simulation workspace and show the insufficient-history state.
   Explain that this fail-open/fail-closed behavior avoids presenting
   unsupported forecasts.

7. **4:10-4:45 - Security and responsive close**
   Briefly mention tenant scoping, authentication, role checks, CSRF, and
   mobile behavior. Show the 390 px dashboard only if it fits the narrative.

8. **4:45-5:00 - Limitations**
   Reiterate SQLite-only support, prototype status, no deployment, rule-based
   fallback without a live LLM test, and the need for representative real
   datasets before assessing model quality.

## Remaining limitations

- No screenshots or screenshot files were captured or added in P2.8.
- P2.8 browser verification was targeted, not a cross-browser or device-lab
  certification.
- The live LLM provider was not configured or tested.
- Forecast and churn quality were not evaluated against representative real
  data.
- PDF, XLSX, and CSV export endpoints have automated coverage, but P2.8 did not
  add or verify retained export image assets.
- No staging, production deployment, TLS proxy, load test, or monitoring was
  performed.
