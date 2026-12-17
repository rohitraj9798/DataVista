# P2.3 — Security Audit & Vulnerability Assessment

## Verdict: PASS WITH LIMITATIONS

The workspace review and isolated security test run found **no confirmed exploitable vulnerabilities** in the inspected application code. This is not a production security certification: deployed infrastructure, secrets, provider configuration, and current upstream CVE advisories were not available for verification.

No application code was changed. No production database, customer data, or production service was accessed.

## Findings

| # | Severity | File | Lines | Vulnerability | Confidence |
|---|----------|------|-------|---------------|------------|

No confirmed vulnerability was identified, so no severity rows apply.

### Confirmed issue disposition

- **Reproduction evidence:** No exploitable issue was reproduced in the inspected code or isolated test execution.
- **Fix implemented:** None; no confirmed vulnerability required a code change.
- **Regression tests added:** None; adding a test without a confirmed defect would not provide a meaningful regression assertion. Existing security tests were run as listed below.

## Security controls reviewed

### Authentication, sessions, CSRF, and rate limiting

- Production startup rejects missing or weak secrets and applies production cookie/debug defaults (`datavista/__init__.py:57-68, 112-130`).
- Production session cookies are configured `HttpOnly`, `SameSite=Lax`, and `Secure`, with an eight-hour lifetime (`datavista/__init__.py:112-123`).
- Login validates user/company state; logout clears the session (`docs/routes.py:228-286`).
- Passwords are hashed with Werkzeug `scrypt` (`docs/routes.py:200, 608`).
- Global Flask-WTF CSRF protection is initialized; the reviewed mutating routes were not exempted (`datavista/extensions.py:3-7`; `datavista/__init__.py:175-186`; `docs/routes.py:280, 416, 480, 558, 1043, 1119, 1224, 1237`).
- Login, registration, and invitation flows use database-backed rate limits with HMAC-SHA256 keyed digests (`datavista/rate_limiting.py:17-69, 125-145`; `docs/routes.py:228-278, 480-620`).

The targeted login test verifies generic responses for known and unknown accounts. Other account-enumeration side channels and any password-reset workflow were not exhaustively assessed. Recovery-related throttling tests do not establish that a dedicated password-reset workflow exists.

### Multi-tenant authorization and IDOR

- Tenant-scoped ORM selects and relationship loads are constrained to the session company; tenant-scoped writes check ownership and reject cross-company relationships (`datavista/tenancy.py:72-118`).
- Core models declare tenant ownership and composite foreign-key relationships (`datavista/models.py:25-46, 265-287, 320-380`).
- Protected route families require authentication, and administrative routes require role checks (`docs/routes.py:90-126, 339-553`).
- Analytics, reporting, ML, and AI dataset resolution uses tenant-scoped queries (`datavista/analytics.py:328-461`; `datavista/reporting.py:375-376`; `datavista/ml_analytics.py:68-69`; `datavista/intelligence.py:1323-1325, 1476-1479, 1620-1623`).
- The Olist importer namespaces external source IDs by company (`datavista/dataset_importer.py:96-128`).
- Existing isolated tests exercised cross-tenant ORM/query and direct-write rejection, tenant roles, and import-quota behavior. No production tenant records were used.

### API authorization, input validation, and error handling

- Reviewed routes validate IDs, dates, report types, numeric ranges, roles, and AI question length (`docs/routes.py:393-424, 799-850, 1043-1068, 1119-1140`).
- API/CSRF/HTTP error handlers return structured errors; unexpected errors expose a trace ID rather than a traceback (`datavista/__init__.py:186-263`).
- Cross-tenant access maps to HTTP 403 (`datavista/__init__.py:207-217`).
- Security headers are applied to HTML and API responses (`datavista/__init__.py:265-282`).
- The reviewed Olist analytics SQL uses bound parameters and tenant IDs (`docs/routes.py:1360-1377`). No untrusted SQL execution was identified.

### File uploads and report exports

- Requests are limited to 10 MB and uploaded filenames are sanitized (`datavista/__init__.py:116`; `docs/routes.py:628-637`).
- CSV rows are bounded at 100,000; XLSX expanded content is bounded at 50 MB (`datavista/data_processing.py:276-312`).
- Uploaded source files are not retained (`docs/routes.py:1224-1319`).
- CSV/XLSX report text escapes spreadsheet formula prefixes (`docs/routes.py:1186-1219`; `datavista/reporting.py:678-690`); PDF text handling uses escaping (`datavista/reporting.py:532-584`).
- The focused test run included backup/report-related coverage, but did not constitute exhaustive fuzzing of malformed files, MIME spoofing, decompression bombs, or resource-exhaustion behavior.

### AI/LLM and SQL behavior

- The configured LLM endpoint must use HTTPS except for explicit localhost HTTP (`datavista/intelligence.py:205-213`).
- Model output is constrained to an allowlist of metrics, dimensions, dates, filters, and limits; filter values are checked against the selected dataset (`datavista/intelligence.py:265-299`).
- LLM output is not treated as SQL; provider/validation failures fall back to rules (`datavista/intelligence.py:301-345`).
- No arbitrary SQL or command execution from model output was identified in the reviewed paths.
- Prompt-injection behavior against a live provider was not tested; deployed provider configuration and credentials were not accessed.

### Database, backup, configuration, and dependencies

- SQLite connections enable foreign-key enforcement; tenant composite constraints are present (`datavista/__init__.py:285-290`; `datavista/models.py:96-109, 280-286, 320-380`).
- Backup code uses SQLite online backup and checks integrity/foreign keys; backup files use mode `0600` (`scripts/db_backup.py:24-55, 88-117`).
- Restore requires explicit confirmation, documents worker shutdown, and supports isolated read-only restore drills (`scripts/db_backup.py:134-176, 180-218, 282-285`).
- Local `pip check` reported no broken requirements. This is not an upstream CVE scan. Locally resolved versions may differ from deployment because requirements are lower-bound-oriented (`requirements.txt:1-12`).
- The local virtual environment did not contain Gunicorn; the deployed server stack was not inspected.

## Tests and checks

| Check | Exact command | Result |
|---|---|---|
| Targeted security scenarios | `venv/bin/python -m pytest -q tests/test_auth_hardening.py::test_repeated_failed_logins_are_throttled_with_non_enumerating_responses tests/test_auth_hardening.py::test_registration_is_throttled_after_configured_attempts tests/test_auth_hardening.py::test_invitation_creation_is_rate_limited_and_csrf_remains_required tests/test_auth_hardening.py::test_invitation_acceptance_is_rate_limited_and_csrf_remains_required tests/test_auth_hardening.py::test_expired_and_reused_invitation_tokens_are_rejected tests/test_saas.py::test_cross_company_writes_are_rejected tests/test_saas.py::test_company_cannot_access_another_tenants_apis_reports_or_user_role tests/test_saas.py::test_csv_upload_and_dashboard_data_stay_with_authenticated_tenant tests/test_saas.py::test_excel_upload_persists_tenant_rows_and_discount_aware_profit tests/test_analytics.py::test_invalid_csv_is_rejected_and_recorded tests/test_reporting.py::test_csv_and_pdf_exports_cover_every_report_type_and_protect_csv_formulas tests/test_intelligence.py::test_untrusted_llm_sql_is_rejected_and_rule_plan_is_used tests/test_intelligence.py::test_validated_llm_plan_is_executed_against_selected_dataset tests/test_intelligence.py::test_llm_request_sends_question_and_fixed_plan_schema_only tests/test_backup_operations.py::test_restore_drill_is_isolated_and_reports_tenant_schema tests/test_backup_operations.py::test_retention_policy_prunes_only_expired_matching_backups` | **16 passed in 3.78s**. |
| Focused security tests | `./venv/bin/python -m pytest -q tests/test_auth_hardening.py tests/test_tenant_integrity.py tests/test_backup_operations.py tests/test_production_config.py tests/test_saas.py` | **54 passed in 5.56s** (reported by the read-only reviewer). |
| Dependency consistency | `./venv/bin/python -m pip check` | **No broken requirements found** (reported by the read-only reviewer). |
| Full test suite | `venv/bin/python -m pytest -q` | **122 passed in 21.56s**, 0 failures, skips, or errors. |

The focused tests exercised login/registration/invitation throttling and hashing, missing-CSRF rejection, production-secret and secure-cookie defaults, cross-tenant query/write rejection, backup integrity/foreign-key checks, isolated restore behavior, tenant roles, and import quotas. These are existing tests; none were weakened or deleted.

## Requested attack-scenario coverage

| Scenario | Status | Evidence and limits |
|---|---|---|
| Cross-company reads through APIs, analytics, reports, exports, AI, and ML | **VERIFIED BY TEST** | `tests/test_saas.py::test_company_cannot_access_another_tenants_apis_reports_or_user_role`; cross-tenant requests return 404, while the caller's own tenant remains accessible. |
| Cross-company writes and tenant relationships | **VERIFIED BY TEST** | `tests/test_saas.py::test_cross_company_writes_are_rejected`; `tests/test_tenant_integrity.py::test_direct_writes_reject_null_ownership_and_cross_tenant_relations`. |
| Cross-company deletes | **NOT IMPLEMENTED** | No tenant delete route was found in `docs/routes.py`. The tested `DELETE` against the user-role endpoint returns 405; no database-level delete/cascade attack was exercised. |
| Authentication requirements and CSRF | **VERIFIED BY TEST** | `tests/test_routes.py::test_protected_dashboard_and_api_require_authentication`; auth-hardening tests reject missing CSRF tokens for invitation mutations. |
| Login, registration, and invitation rate limits / login enumeration response | **VERIFIED BY TEST** | Auth-hardening tests verify throttling, recovery windows, `429`/`Retry-After`, and generic responses for known and unknown login failures. |
| CSV/XLSX upload tenant assignment | **VERIFIED BY TEST** | `tests/test_saas.py::test_csv_upload_and_dashboard_data_stay_with_authenticated_tenant`, `test_excel_upload_persists_tenant_rows_and_discount_aware_profit`; imported rows remain tenant-scoped. |
| Malformed CSV and spreadsheet formula output | **VERIFIED BY TEST** | `tests/test_analytics.py::test_invalid_csv_is_rejected_and_recorded`; `tests/test_reporting.py::test_csv_and_pdf_exports_cover_every_report_type_and_protect_csv_formulas`. |
| Valid XLSX parsing | **VERIFIED BY TEST** | XLSX import and tenant persistence are covered by the two SaaS tests above. |
| Malformed XLSX, malicious filenames, disallowed extensions, MIME mismatch, exact upload-size/row/expanded-size limits | **CODE-REVIEW ONLY / NOT TESTED** | Validation and bounds are present in `datavista/data_processing.py` and `docs/routes.py`, but no boundary/fuzz tests for these cases were found. MIME metadata is not validated; extension and parser validation are used. No exploit was demonstrated. |
| AI prompt injection, cross-tenant AI access, and arbitrary SQL through model output | **VERIFIED BY TEST** | `tests/test_intelligence.py::test_untrusted_llm_sql_is_rejected_and_rule_plan_is_used`, `test_validated_llm_plan_is_executed_against_selected_dataset`, `test_llm_request_sends_question_and_fixed_plan_schema_only`, and the SaaS cross-tenant API test. |
| Backup creation, restore drill, retention, integrity, and filesystem permissions | **VERIFIED BY TEST** | Backup-operation tests cover restore integrity/foreign keys, isolated drills, retention, and rejection of group/other-writable backup directories. |
| Production CLI operator authorization, encryption, off-site storage, and scheduled backup identity | **NOT TESTED** | CLI operations rely on host account and filesystem controls; deployed permissions and storage configuration were not available. |

These are coverage statements about the existing tests and reviewed code, not a claim that every possible malicious input or deployed configuration was exhaustively tested.

## Unverified production risks

These are deployment verification gaps, not confirmed application vulnerabilities:

- TLS termination, public listener exposure, reverse-proxy trust settings, and forwarded-header behavior were not inspected (`datavista/__init__.py:132-138`; `docs/saas_operations.md:48-65`).
- Production database type, credentials, MySQL TLS settings, filesystem permissions, and secret-manager configuration were not inspected (`datavista/__init__.py:103-104`; `.env.example:3-20`).
- Deployed LLM provider endpoint, credentials, egress controls, and provider behavior were not verified (`datavista/intelligence.py:205-250`; `.env.example:22-24`).
- No internet CVE database or vendor advisories were queried; current dependency vulnerability status is therefore unknown.
- Backup encryption/key management, off-host storage, retention enforcement, and operational monitoring were not verified (`scripts/db_backup.py:88-117`).
- Account-enumeration edge cases and password-reset behavior were not exhaustively assessed.

No deployment, live restore, production database operation, or real-customer-data test was performed.
