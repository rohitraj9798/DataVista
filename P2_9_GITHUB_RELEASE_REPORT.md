# P2.9 - Final GitHub Repository Release Review

## P2.9 result (historical)

**Repository release status: ready for a staged, owner-approved review; not
approved or published.**

P2.9 performed a public-release safety review of the source tree and release
documentation. No Git operations, repository creation, commit, remote,
publication, deployment, license addition, dependency change, or application
logic change was performed.

## Current status update — 2026-12-18

This update records changes made after the P2.9 review. The findings below that
say screenshots or a license were absent are historical P2.9 findings; they
describe the project at that review point and have not been rewritten.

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
- [requirements.lock](requirements.lock) now pins direct and transitive
  dependencies with hashes. [.github/workflows/tests.yml](.github/workflows/tests.yml)
  runs the hash-verified install and tests on pushes and pull requests using
  Ubuntu and Python 3.13.
- The latest verified full suite passed **123 tests in 40.20s** using locked
  dependencies and in-memory SQLite.
- Production deployment has not occurred.
- The workspace has not been initialized as a Git repository. No GitHub
  repository has been created; no commit, push, or publication has occurred.

The only remaining ignore-policy decision is whether to add broader
extension-based ignore rules for downloaded/generated exports. Export
directories are ignored, but CSV/XLSX/PDF extensions are not globally ignored.
Final staged-file review and owner approval remain pending.

## Recommended current public release file scope

Include the application and test directories (`datavista/`, `scripts/`,
`templates/`, `static/`, `tests/`), root application/setup files, the MIT
`LICENSE`, `.env.example`, `.gitignore`, `requirements.txt`, `requirements.lock`,
`pytest.ini`, `.github/workflows/tests.yml`, `docs/routes.py`, top-level
`docs/*.md`, `docs/business_queries.sql`, the five approved screenshots, and
the current README-linked release reports. Exclude `docs/submission/`; its
outdated submission materials are not part of this release.

## Historical P2.9 review findings

The sections below preserve the P2.9 findings as recorded at that review point.
Statements that screenshots or a license were absent, or that screenshots still
needed owner approval, describe that earlier state. Refer to the current status
update above for the present screenshot and license status.

## Scope and safety

Reviewed:

- `GITHUB_RELEASE_AUDIT.md`
- `GITHUB_RELEASE_CHECKLIST.md`
- `P2_8_SCREENSHOT_DEMO_REPORT.md`
- `README.md`
- `.gitignore`
- `requirements.txt`
- `.env.example`
- Project filenames and text outside `venv/` and `instance/`
- Internal Markdown relative-link targets
- Direct package imports and dependency references

Safety boundaries:

- No local database or database sidecar contents were opened or queried.
- No backup or restore file was opened.
- No real customer data was accessed.
- No credentials or secret values were printed.
- No staged repository state was created because Git is not initialized and no
  Git operation was performed.

## Secrets, private data, and generated files

### Findings

- No `.env` file was found.
- `.env.example` contains blank `SECRET_KEY` and `LLM_API_KEY` values and local
  development defaults.
- No high-confidence API token, cloud access-key, private-key, or provider-key
  pattern was found in project text outside dependencies and local database
  directories.
- Email-like strings found in source and tests are placeholders or test domains,
  including `.example`, `.example.test`, and `.example.com`.
- No backup, restore, generated-export, or generated-report file was found
  outside ignored virtual-environment package data.
- Local `instance/datavista.db` and `instance/datavista.sqbpro` files exist. They
  are ignored, were not opened or used, and must remain excluded.
- Local `.DS_Store` files exist under the project and are covered by
  `.gitignore`.
- `venv/` and `.pytest_cache/` exist locally and are ignored.
- No Git metadata exists in the workspace.

This is a targeted review, not a guarantee against every possible secret format.
After an owner approves Git operations, rerun a secret scanner over the exact
staged content.

## README and documentation accuracy

### Verified

- The README accurately identifies DataVista as an educational and portfolio
  prototype that has not been deployed.
- The README accurately explains SQLite support, synthetic demo seeding,
  tenant scoping, exports, eligibility-gated analytics, optional LLM behavior,
  and the absence of real-model-quality evidence.
- The test command uses in-memory SQLite and test mode.
- Internal Markdown relative-link verification found 0 broken targets.
- P2.6 and P2.7 evidence remain consistent with the P2.8 and P2.9 review.

### Documentation correction made

The README's known-limitations section previously said:

- "SQLite is the only supported application database today. MySQL migration and
  built-in backup support are not implemented."

This could be read as contradictory to the implemented SQLite backup/restore
feature. P2.9 changed it to distinguish MySQL support from SQLite backup
support:

- "SQLite is the only supported application database today. MySQL migration,
  native MySQL deployment, and MySQL backup support are not implemented."

No application logic was changed.

## Screenshots

No genuine application screenshot assets or fabricated placeholders were found.
The README's screenshot section remains accurate: screenshots are missing.

### Genuine screenshot capture method

1. Start DataVista with an isolated in-memory SQLite database.
2. Use `SEED_DEMO_DATA=false` and create/import only synthetic data.
3. Use an `.invalid` or reserved `.example` identity where an account label is
   needed.
4. Disable browser profile, extension, notification, developer-tool, and
   autocomplete UI.
5. Capture landing and auth screens with no entered password or API key.
6. Capture the dashboard only after KPI count-up animations settle.
7. Capture the dataset import, analytics, assistant, report, ML limitation,
   and one authenticated mobile screen only if the synthetic data can show them
   honestly.
8. Use `1440 x 900` as the primary desktop viewport and `390 x 844` as the
   primary mobile viewport.
9. Inspect each image for real names, emails, account names, URLs with IDs,
   secrets, local paths, and browser tokens.
10. Label synthetic demo captures clearly where needed and do not imply real
    model quality or business results.

Detailed capture sequence and verification instructions are in
[P2_8_SCREENSHOT_DEMO_REPORT.md](P2_8_SCREENSHOT_DEMO_REPORT.md).

## Dependencies

All dependencies remain unchanged.

| Package | Review result |
|---|---|
| Flask, Flask-SQLAlchemy, Flask-WTF | Direct application use |
| pandas, NumPy | Direct application use |
| scikit-learn | Direct ML use |
| python-dotenv | Direct environment/config use |
| ReportLab | Direct PDF export use |
| openpyxl | Direct XLSX export/use in tests |
| pytest | Direct test dependency |
| Gunicorn | Deployment WSGI entrypoint; kept for deployment guidance |
| PyMySQL | No direct application import or supported MySQL path found; likely unused in the current SQLite-only implementation |

Dependency recommendations:

- Do not remove `PyMySQL` automatically; removing it requires owner approval
  and a separate dependency-cleanup/installation check.
- Keep Gunicorn unless the owner deliberately narrows deployment support.
- Add a lock file only as a separate reproducibility decision.
- Add a GitHub Actions workflow only after the owner approves CI scope.

## License status and options

No `LICENSE`, `COPYING`, or project license file exists.

Available owner options:

- Add MIT for a permissive, reusable portfolio license.
- Add Apache-2.0 for a permissive license with an explicit patent grant.
- Add GPL-3.0-only or GPL-3.0-or-later for copyleft terms.
- Add a different license after legal review.
- Deliberately publish without a license. This permits viewing but does not
  grant a standard reuse, modification, or redistribution license.

No option was selected and no license was added. Adding a license is an
owner/legal decision.

## Include/exclude list

### Should be included

- `app.py`
- `datavista/`
- `docs/routes.py`
- `templates/`
- `static/`
- `scripts/`
- `tests/`
- `docs/`
- `README.md`
- `requirements.txt`
- `pytest.ini`
- `.env.example`
- `.gitignore`
- P2.x audit and final reports
- `GITHUB_RELEASE_AUDIT.md`
- `GITHUB_RELEASE_CHECKLIST.md`
- `P2_8_SCREENSHOT_DEMO_REPORT.md`
- `P2_9_GITHUB_RELEASE_REPORT.md`
- Genuine sanitized screenshot files only after owner approval and capture

### Must be excluded

- `.env` and every real/derived environment file
- `instance/`, including `datavista.db` and `datavista.sqbpro`
- `venv/` and `.venv/`
- `env/` and `ENV/`
- `.pytest_cache/`
- `__pycache__/` and `*.py[cod]`
- `.mypy_cache/`, `.ruff_cache/`, `.tox/`, `htmlcov/`
- `.coverage`
- `.DS_Store`
- SQLite, SQLite sidecars, `*.db-*`, `*.sqlite-*`
- `*.bak`, `*.backup`, `*.restore`, `*.tmp`, `*.temp`, `*.log`
- `backups/`
- `exports/`
- `generated_reports/`
- Backup or restore directories
- User uploads, customer datasets, generated reports, and real database exports
- Any screenshot containing personal information or visible secrets
- Any private key, credential, token, password, or cloud access file

`*.csv` and `*.xlsx` are not globally ignored. Include test fixtures or source
data only after confirming they are synthetic/sanitized and intentionally
versioned.

## Validation performed

- Targeted secret and private-data scan: no confirmed secret or real customer
  personal-data evidence found.
- Sensitive/generated filename scan: no `.env`, backup, export, or restore file
  found outside ignored/local-state paths.
- Local database and sidecar filenames found: `instance/datavista.db`,
  `instance/datavista.sqbpro`; contents were not opened.
- Internal Markdown relative-link scan: 0 broken targets.
- P2.8 isolated browser verification: dashboard, import, analytics, assistant,
  reports, and ML limitation states were exercised.
- P2.9 did not rerun the test suite; P2.8 recorded 123 passing tests under an
  explicitly isolated in-memory SQLite test command.

## Remaining limitations

- No cross-browser/device-lab or staging/production validation was performed.
- No live external LLM provider was configured.
- No genuine screenshots exist yet.
- No lock file or CI workflow was added.
- No license was added.
- No database or backup contents were inspected.
- No Git staging or exact staged-file secret scan was performed.
- Publishing or public reuse remains an owner decision.
