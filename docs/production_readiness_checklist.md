# Production readiness checklist

Use this checklist with the deployment owner and security/operations reviewers.
An automated test pass does not make an unchecked production item complete.

## Application and release

- [ ] Confirm the release commit, Python version, dependency lock/approval
      process, and artifact provenance.
- [ ] Confirm `DATAVISTA_ENV=production`; verify strong `SECRET_KEY` is present
      in the secret manager and not in source control or logs.
- [ ] For Vercel Preview and Production, confirm `DATAVISTA_ENV` and
      `DATAVISTA_RESOURCE_ENV` match `VERCEL_ENV`. Manually verify Preview and
      Production point to separate intended Neon resources and R2 buckets;
      matching marker values alone do not prove resource isolation.
- [ ] Confirm debug is off, demo seeding is off, secure cookies are on, and
      worker startup does not initialize or migrate the database.
- [ ] Run `python -m scripts.init_db --no-demo` only as an approved one-off
      SQLite initialization/migration step.
- [ ] Back up an existing database and verify the backup before any migration.
- [ ] Run `python -m scripts.tenant_integrity` and resolve all findings before
      starting workers.
- [ ] Confirm application, templates, static assets, routes, and runtime
      dependencies are present in the release artifact.

## Database and capacity

- [ ] Use SQLite only with the current migration and backup implementation.
- [ ] Confirm workload, storage durability, free space, write contention,
      concurrency, and single-host recovery characteristics with representative
      load tests. No capacity thresholds are established by this project.
- [ ] Do not use MySQL as the app database: the current tenant migration refuses
      non-SQLite dialects. MySQL requires implementation and validation of
      migrations and recovery before it can be considered.
- [ ] Place the database on protected persistent storage with least-privilege
      filesystem permissions, outside public/static paths.
- [ ] Confirm an approved backup schedule, retention, encryption, off-site
      replication, alerting, and restore operator procedure.
- [ ] Complete an isolated restore drill and application smoke test before
      launch and after schema changes.

## Network and proxy

- [ ] Put a maintained reverse proxy/load balancer in front of Gunicorn.
- [ ] Enforce HTTPS and certificate renewal; do not expose Gunicorn directly.
- [ ] Confirm the proxy overwrites forwarded headers before enabling matching
      `PROXY_FIX_X_*` hop counts.
- [ ] Configure proxy request-size/time limits and verify upload handling.
- [ ] Restrict inbound network paths to intended public services and internal
      health/administration access.

## Identity, tenant boundaries, and privacy

- [ ] Review authentication, tenant-scoped reads/writes, roles, CSRF, rate
      limits, secure cookie flags, and file handling for the release.
- [ ] Use isolated Company A/Company B tests for cross-company APIs, reports,
      exports, imports, and analytics.
- [ ] Confirm operator access to full-database backups is restricted; backups
      contain every tenant's records and password hashes.
- [ ] Decide whether the optional AI provider is allowed; review its data
      processing terms, egress, regional handling, and key management.
- [ ] Configure a controlled identity-verification process for account recovery;
      the application has no self-service password reset or email-verification
      flow.

## Monitoring and support

- [ ] Monitor `/health` and understand that it checks database availability,
      not full readiness.
- [ ] Restrict, rotate, and retain Gunicorn/application logs. Protect diagnostic
      tracebacks and redact secrets in the host logging pipeline.
- [ ] Configure alerts for health failures, backup failures/staleness, disk
      capacity, rate-limit anomalies, and provider timeouts.
- [ ] Assign owners for incident response, database restore, key rotation, and
      dependency/security updates.
- [ ] Approve RPO/RTO targets and exercise the recovery procedure.

## Current project status

- Production configuration guards and SQLite backup/migration tests exist.
- No staging or production host, managed secrets, TLS proxy, backup monitoring,
  off-site storage, or capacity test was validated in this workspace.
- The local environment had no Docker executable and the project has no Docker
  configuration. Container readiness is not established.
- The current application is not production-ready until the unchecked
  infrastructure and operational controls are implemented and validated.
