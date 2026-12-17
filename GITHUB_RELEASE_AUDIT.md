# P2.7 — GitHub Release Audit

## P2.7 result (historical)

**Release preparation: ready for owner review; not published.** The workspace is not a Git repository. No Git operation, repository creation, commit, remote configuration, or push was performed.

The project is a portfolio prototype, not a production deployment. Keep that distinction in the public description and README.

## Current status update — 2026-12-18

This update is subsequent to the P2.7 audit below. P2.7's findings that no
screenshots or license were present describe the project at that audit point;
they are historical and have not been rewritten as if these assets existed
then.

- The five owner-approved screenshots are now present:
  [landing.png](docs/screenshots/landing.png),
  [registration.png](docs/screenshots/registration.png),
  [login.png](docs/screenshots/login.png),
  [import-empty-state.png](docs/screenshots/import-empty-state.png), and
  [settings.png](docs/screenshots/settings.png).
- The root [LICENSE](LICENSE) now contains the standard MIT License with
  `Copyright (c) 2026 Rohit Kumar`.
- `PyMySQL>=1.1` has been removed from `requirements.txt`; SQLite remains the
  only supported application database.
- [requirements.lock](requirements.lock) pins direct and transitive
  dependencies with hashes. [.github/workflows/tests.yml](.github/workflows/tests.yml)
  runs the hash-verified install and test suite on pushes and pull requests
  using Ubuntu and Python 3.13.
- The latest verified full suite passed **123 tests in 40.20s** using locked
  dependencies and in-memory SQLite.
- Production deployment has not occurred.
- The workspace still has no Git metadata. No GitHub repository, commit, push,
  or publication has occurred.

The only remaining ignore-policy decision is whether to add broader
extension-based rules for downloaded/generated exports. Export directories are
ignored, but CSV/XLSX/PDF extensions are not globally ignored. Final staged-file
review and owner approval remain pending.

## Recommended public release file scope

Include the application and test directories (`datavista/`, `scripts/`,
`templates/`, `static/`, `tests/`), root setup files, `requirements.txt`,
`requirements.lock`, `LICENSE`, `.env.example`, `.gitignore`,
`.github/workflows/tests.yml`, `docs/routes.py`, top-level `docs/*.md`,
`docs/business_queries.sql`, the five approved screenshots, and the current
README-linked release reports. Exclude `docs/submission/`; it contains outdated
submission materials and is not part of this release.

## Historical P2.7 audit findings

The findings below record the project as it stood during P2.7. Statements about
missing screenshots or a missing license are historical; see the current status
update above for their resolution.

The README's documented isolated test command was run during P2.7: **123 passed
in 21.79s**. No application logic changed. The latest locked-dependency result
is recorded in the current status update above.

## Project structure reviewed

| Path | Purpose |
|---|---|
| `app.py` | Flask application entry point. |
| `datavista/` | Application factory, data processing, database/schema setup, tenant controls, analytics, reporting, ML, and AI planning. |
| `docs/routes.py` | Flask web and API route implementation (executable application code despite its location under `docs/`). |
| `templates/`, `static/` | Jinja pages/components, CSS, JavaScript, and favicon. |
| `scripts/` | Database initialization, imports, backup/restore, scheduled reports, and tenant utilities. |
| `tests/` | Authentication, tenant, analytics, financial, reporting, ML/AI, production-config, and backup tests. |
| `docs/` | Architecture, database/API, ML/AI, operations, deployment, and portfolio documentation. |
| Root audit reports | P2.1–P2.6 project reports and this release-preparation documentation. |
| `venv/`, `instance/`, `.pytest_cache/`, `__pycache__/`, `.DS_Store` | Local environment/runtime/editor artifacts; do not publish. Existing files were not deleted. |

At the time of P2.7, no `LICENSE` file, GitHub Actions workflow, or screenshot
assets were found. `docs/submission/screenshots_checklist.md` is guidance, not
an image asset.

## README review

The README describes the implemented Flask/SQLite application, CSV/XLSX imports, tenant-scoped analytics, exports, eligibility-gated forecasting/churn, rule-based and optional LLM-backed business questions, security controls, local setup, and known limitations. It correctly states that the project has not been deployed and that SQLite is the supported application database.

P2.7 updates:

- Added textual screenshot slots without fabricating or linking nonexistent images.
- Changed the test command to explicitly select test mode and in-memory SQLite, reducing risk of tests using the local development database.
- Linked the P2.6 acceptance and P2.7 release documents.

## Configuration and dependency review

- `.env.example` is the only `.env*` file found by filename. It has blank `SECRET_KEY` and `LLM_API_KEY`, local SQLite configuration, demo seeding disabled, and `SESSION_COOKIE_SECURE=false` for local HTTP. The file is a development template; production configuration must provide its own strong secret and secure cookies.
- No `.env` file was read. The README and ignore rules instruct users not to commit one.
- `requirements.txt` was reviewed and left unchanged. It lists Flask/SQLAlchemy/WTF, pandas/NumPy/scikit-learn, pytest, python-dotenv, ReportLab, openpyxl, Gunicorn, and PyMySQL. PyMySQL is declared but there is no active application use, and the tenant migration rejects MySQL. Confirm whether to remove this unused driver in a separate dependency cleanup; it was not removed without an approved justification.
- Dependency requirements are lower-bound ranges in most cases; there is no lock file. Reproducible dependency locking is a recommended follow-up, not a change made for this release-preparation task.

## Ignore rules and generated files

The original `.gitignore` already protected `.env*` (allowing `.env.example`), `instance/`, SQLite databases and common sidecars, backups, logs, temporary files, virtualenv `venv/`, Python bytecode, and pytest/coverage artifacts.

P2.7 also added rules for common `.venv`/`env` environments, SQLite 3 sidecars, macOS `.DS_Store`, additional Python caches, temporary/backup suffix variants, and `exports/` / `generated_reports/` directories.

Report exports are returned by the application; CSV/PDF generation uses in-memory output and XLSX uses a temporary file. No generated export files were found in the project tree outside dependency files. CSV/XLSX extensions are deliberately **not** ignored globally, so source datasets and test fixtures can still be intentionally versioned. Save any manually downloaded/generated reports under an ignored export directory.

The local `instance/datavista.db` and `instance/datavista.sqbpro` exist by filename and are now covered by ignore rules. Their contents were not opened, searched, changed, or staged.

## Secret and personal-data scan

Scanned project text files for common provider-token formats, cloud access-key IDs, private-key markers, credential-like assignments, and non-placeholder email addresses. The scan did not print matched values.

- No high-confidence API/provider token, cloud access key, or private-key marker was found.
- No non-placeholder email-like address was found outside tests.
- Credential-like matches in test files are synthetic test values. Documentation includes explicit instructions/placeholders for values from a secret manager and an ellipsis placeholder for an optional LLM key; neither is a credential.
- P2.6’s command examples contained a disposable test-only session-key literal. It has been omitted from the public-facing rerun commands; test mode generates an ephemeral key.
- No `.env` file or credential-named file was found by filename. Local databases were excluded from content scanning.

This is a targeted local scan, not a guarantee against every possible secret format. Review the final staged file list and use GitHub’s secret scanning before publication.

## Documentation links

**85 internal Markdown file links** were checked after the README and release documents were updated; no broken relative targets were found. The audit checks file targets; it does not validate external websites or every heading anchor.

## Suggested GitHub repository metadata

**Description**

> Tenant-aware e-commerce analytics prototype built with Flask: validate CSV/XLSX imports, explore financial and product/customer metrics, export reports, and evaluate eligibility-gated forecasts, churn signals, and natural-language business questions.

**Topics**

`python` · `flask` · `business-intelligence` · `data-analytics` · `ecommerce-analytics` · `multi-tenant` · `machine-learning` · `sqlite` · `sqlalchemy` · `dashboard` · `csv-import`

## P2.7 owner decisions (historical)

The following items were open at P2.7. The license, screenshot, PyMySQL,
lockfile, and CI items have since been resolved as noted in the current status
update. Export ignore policy and final staged-file review remain open.

1. Choose and add an appropriate license, or deliberately publish without granting reuse rights. No license was created because this is an owner/legal choice.
2. Decide whether to add genuine, sanitized screenshots; do not add placeholders as image files.
3. Decide whether to remove the unused PyMySQL dependency and whether to add a dependency lock file.
4. Optionally add a GitHub Actions workflow for clean-environment testing.
5. Review the staged file list to ensure local databases, backups, `.env`, and generated exports are excluded.

See [GITHUB_RELEASE_CHECKLIST.md](GITHUB_RELEASE_CHECKLIST.md) for the manual publication sequence. No publication step has been executed.
