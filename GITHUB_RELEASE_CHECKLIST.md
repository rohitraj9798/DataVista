# DataVista — GitHub Release Checklist

Use this checklist before making the portfolio repository public. No GitHub repository or Git history has been created as part of P2.7.

## Current release status — 2026-12-18

- The five approved screenshots are now present:
  [landing.png](docs/screenshots/landing.png),
  [registration.png](docs/screenshots/registration.png),
  [login.png](docs/screenshots/login.png),
  [import-empty-state.png](docs/screenshots/import-empty-state.png), and
  [settings.png](docs/screenshots/settings.png). The README gallery references
  these files.
- The root [LICENSE](LICENSE) now contains the standard MIT License with
  `Copyright (c) 2026 Rohit Kumar`.
- `PyMySQL>=1.1` has been removed from `requirements.txt`; SQLite remains the
  only supported application database.
- [requirements.lock](requirements.lock) pins direct and transitive
  dependencies with hashes. [.github/workflows/tests.yml](.github/workflows/tests.yml)
  installs it with hash verification and runs tests on pushes and pull requests
  using Ubuntu and Python 3.13.
- The latest verified full suite passed **123 tests in 40.20s** using locked
  dependencies and in-memory SQLite.
- Production deployment has not occurred.
- Earlier P2.7/P2.9 findings that screenshots or a license were absent describe
  the project at those audit points; they are not the current status.
- No GitHub repository, Git history, commit, or publication has been created.

## Recommended public release file scope

Include the application and tests (`app.py`, `datavista/`, `scripts/`,
`templates/`, `static/`, `tests/`), the root setup and dependency files,
`.github/workflows/tests.yml`, `docs/routes.py`, `docs/*.md`,
`docs/business_queries.sql`, the five approved screenshots, and the current
release reports listed below. Do **not** include `docs/submission/`; it contains
outdated submission materials and is excluded from this release.

Remaining owner decision: choose whether to add broader extension-based ignore
rules for downloaded/generated exports. Export directories are ignored, but
CSV/XLSX/PDF extensions are not globally ignored; keep such files in the
ignored export directories.

## Historical P2.9 final review result

- P2.9 found no public-release-blocking secret or private-data evidence in the
  reviewed project text. The exact staged-content scan must still be rerun after
  any future license, screenshot, or documentation changes.
- No `.env`, backup, restore file, generated export, or `.git` metadata was found.
  The local `instance/datavista.db` and `instance/datavista.sqbpro` files exist,
  are covered by ignore rules, and must not be added. Their contents were not
  opened or used for P2.9.
- `.DS_Store` files exist locally and are ignored. Virtual environments,
  pytest caches, and `venv/` are ignored.
- Internal Markdown link validation passed with 0 broken relative targets.
- At the time of the P2.8/P2.9 reviews, no genuine screenshot files were
  available. The five approved screenshots listed in the current status above
  were added later.
- P2.9 corrected the README's known-limitations wording so it distinguishes
  MySQL from the implemented SQLite backup and restore tooling.
- P2.9 also identified `PyMySQL` as currently unused by application code and
  unsupported for this SQLite-only migration path. It was not removed.
- No `LICENSE` file existed at the time of P2.9. The owner subsequently
  approved and added the root MIT License listed above.

The full P2.9 findings are recorded in
[P2_9_GITHUB_RELEASE_REPORT.md](P2_9_GITHUB_RELEASE_REPORT.md).

## Content and owner decisions

- [x] Confirm the README and the project’s **prototype / not deployed** status are accurate.
- [x] Choose and add an explicit license: MIT, copyright `Copyright (c) 2026 Rohit Kumar`.
- [x] Add the five owner-approved screenshots listed in the current release status.
- [x] Remove the unused PyMySQL dependency; SQLite remains the only supported application database.
- [x] Add the hash-bearing dependency lock file.
- [x] Add GitHub Actions CI for pushes and pull requests.
- [ ] Decide whether to add broader extension-based ignore rules for downloaded/generated exports.
- [x] Review the [release audit](GITHUB_RELEASE_AUDIT.md) and [P2.6 acceptance report](P2_6_FINAL_ACCEPTANCE_REPORT.md).
- [x] Review the [P2.8 screenshot preparation report](P2_8_SCREENSHOT_DEMO_REPORT.md) and [P2.9 final release report](P2_9_GITHUB_RELEASE_REPORT.md).

## Files and secrets

- [x] Confirm `.env.example` contains placeholders only; create no real `.env` in the public repository.
- [x] Confirm the root [LICENSE](LICENSE) contains the approved MIT License.
- [x] Confirm the five approved screenshot files listed above are present.
- [x] Confirm `.env`, `instance/`, SQLite files and sidecars, backup files/directories, virtual environments, caches, logs, temporary files, `.DS_Store`, and generated-export directories are covered by `.gitignore`.
- [ ] Do not publish `instance/datavista.db`, `instance/datavista.sqbpro`, customer uploads, backups, or downloaded reports.
- [ ] Review the staged file names and contents without exposing credential values. Do not stage a real API key, password, `SECRET_KEY`, or database URL.
- [ ] Keep source CSV/XLSX fixtures only when they are synthetic, sanitized, and intentionally part of tests.

## Validation

- [x] In a clean Python 3.13 environment, install dependencies from `requirements.lock` with hash verification.
- [x] Run the README test command with `DATAVISTA_ENV=test` and `DATABASE_URL=sqlite://`; **123 passed in 40.20s**.
- [ ] Review changes for whitespace errors and confirm no unexpected application or database files are staged.
- [ ] Re-run the local secret scan or an approved secret scanner on the exact staged content.

The latest verified full-suite run used the locked dependencies in a disposable
Python 3.13 environment with in-memory SQLite: **123 passed in 40.20s**. Earlier
P2.6/P2.7 test results are historical.

## Manual GitHub publication sequence

The following steps are instructions only; they were **not** executed. The workspace currently has no Git metadata. Before I perform any Git operation, I will wait for your explicit approval.

1. On GitHub, create an empty repository. Choose its public/private visibility only after reviewing the files. Do not ask GitHub to create a README, license, or `.gitignore`; those files already exist or are owner decisions.
2. After you approve local Git operations, from the project root:

   ```bash
   git init -b main
   git add -A
   git status --short --ignored
   git diff --cached --name-only
   git diff --cached --check
   ```

3. Inspect the staged names and contents. Confirm `instance/`, `.env`, virtualenvs, backups, user datasets, and generated exports are absent. Do not continue if a sensitive or unexpected file is staged.
4. After you approve committing:

   ```bash
   git commit -m "Prepare DataVista portfolio release"
   ```

5. Add the remote URL from your GitHub repository and publish only after you approve:

   ```bash
   git remote add origin https://github.com/<username>/<repository>.git
   git push -u origin main
   ```

6. On GitHub, add the description and topics from the release audit. Recheck repository visibility, README rendering, links, screenshots, and the published file list.

No Git initialization, staging, commit, remote configuration, push, or publication was performed for this task.
