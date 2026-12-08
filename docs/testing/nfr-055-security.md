# NFR-055 — Input validation and web security checks (MET-118)

Linear: [MET-118](https://linear.app/metroisjustabus-ase/issue/MET-118). Branch `MET-118-web-security`,
base `origin/main` `ec050cb`. All runs on 2026-12-07 (UTC) on a developer laptop (Windows 11, Docker 29.9.3).

Acceptance criteria:
1. Server-side validation handles malformed and unauthorised input independently of client validation.
2. Security checks address relevant common web vulnerabilities and keep findings, fixes and verification evidence.

## Scope

| In scope | Not in scope |
|---|---|
| Write endpoints and their authentication/authorisation in core-backend, ticketing-service, notification-service, payment-sim | A penetration test or active (attack) scanning |
| Static analysis of Python service code; known-vulnerable dependencies in committed lockfiles and in resolved requirement sets | occupancy-service (not in the repository), validator-sim and disruption-sim behaviour |
| Passive OWASP ZAP baseline against the disposable MET-83 stack, through the web app's same-origin proxy | The shared dev VM and production: nothing was scanned there |

## Tools, versions and when the data was taken

| Tool | Version | Rules / data | Taken (UTC) | Used in |
|---|---|---|---|---|
| bandit | 1.9.4 | built-in plugins | 2026-12-07 | CI `security` job and local |
| Trivy | 0.77.0 (sha256 `c9504e6f…cd9a6`) | vulnerability DB v2, `UpdatedAt` 2026-12-07 07:04:39 | DB downloaded 2026-12-07 12:01:04 | CI `security` job and local |
| pip-audit | 2.10.1 | PyPI/OSV advisories at run time | 2026-12-07 11:51:26 | local only |
| npm audit | npm 11.20.0 | npm registry advisories at run time | 2026-12-07 | local only |
| Semgrep | 1.188.0 | registry rulesets `p/python`, `p/django`, `p/secrets` (193 rules) at run time | 2026-12-07 | local only |
| OWASP ZAP | 2.17.1, `zaproxy/zap-stable@sha256:d0fa70b1…437c` (image built 2026-11-29) | baseline passive rules bundled in that image, incl. the nginx known-vulnerabilities list | first run 12:14, re-run 12:46 | local only |

Trivy, npm audit, pip-audit and Semgrep download advisories or rules at run time, so the same commands can give
different results on another day. Compare a later run with the dates above.

## CI job `security`

[ci.yml](../../.github/workflows/ci.yml), job `security`: least-privilege workflow token, `persist-credentials: false`,
pinned tool versions, Trivy downloaded and checked against its sha256 like gitleaks. It fails only on:
- bandit findings of **high** severity with at least medium confidence (`-lll -ii`);
- Trivy **HIGH/CRITICAL** vulnerabilities in committed lockfiles (`uv.lock`, `apps/web/package-lock.json`).

It is not added to `build-images.needs` (other jobs unchanged). Semgrep is not in CI: its registry rules are fetched
unpinned at run time and, for this Python code, overlap bandit; it was run once locally for the record.
pip-audit is not in CI because it cannot filter by severity; Trivy covers the same lockfiles with a severity gate.

## Exact commands

Run from the repository root unless stated otherwise.

```bash
# bandit (same as CI)
uvx bandit==1.9.4 -r apps simulators packages -lll -ii -x '*/tests/*,*/.venv/*,*/migrations/*,*/node_modules/*,*/test_*.py'
# bandit, all severities, for the findings table
uvx bandit==1.9.4 -r apps simulators packages -x '<same excludes>' -f json -o bandit.json

# Trivy (CI runs the release binary; locally the same version from its image, on a copy of the git-tracked files)
trivy fs --scanners vuln --severity HIGH,CRITICAL --exit-code 1 --no-progress .
docker run --rm -v <tracked-files-copy>:/src:ro aquasec/trivy:0.77.0 fs --scanners vuln --format json /src

# pip-audit: locked projects from uv.lock, the others resolved from pyproject.toml without writing a lockfile
uv export --locked --project <dir> --all-groups --no-hashes --format requirements-txt > <name>.txt
(cd <dir> && uv pip compile pyproject.toml --group dev --python-version 3.13 --no-header --no-annotate) > <name>.txt
uvx pip-audit==2.10.1 -r <name>.txt --no-deps --disable-pip -f json

# npm audit (from apps/web)
npm audit --json --package-lock-only

# Semgrep
uvx semgrep==1.188.0 scan --config p/python --config p/django --config p/secrets --metrics off \
  --exclude .venv --exclude node_modules --exclude tests --exclude migrations apps simulators packages contracts

# ZAP baseline on the disposable MET-83 stack (needs Docker; builds, scans and removes the stack)
uv run tests/system/zap_baseline.py --report-dir docs/testing/nfr-055-zap
```

## Findings

| # | Tool | Severity | Location | Finding | Decision | Reason |
|---|---|---|---|---|---|---|
| 1 | NFR-055 test | Validation gap (no scanner severity) | `apps/notification-service/preferences/api/serializers.py` (`PUT /api/notifications/v1/preferences`) | Bulk items were `DictField`: a missing `channel`/`enabled` or non-boolean `enabled` raised `KeyError`/reached the model and returned 500 `INTERNAL_ERROR` | **Fixed** | Items now use `PreferenceBulkItemRequestSerializer` (same field rules as the single-channel update); the three cases return 400 `VALIDATION_ERROR` |
| 2 | NFR-055 test | Low | `simulators/payment-sim` | Errors use the simulator's contracted shape (`{"error":{"code"}}`, DRF `{"detail"}` for 401) instead of the platform shape with `message` and `correlationId` | Accepted (team decision) | Defined by `contracts/openapi/payment-sim.v1.json`; changing it is a contract change. Tests assert the contract and no internals. Follow-up issue to align |
| 3 | Review of the tested endpoints | Open | `apps/core-backend/disruptions` (`description`), `apps/ticketing-service/ticket_types` (`description`, `terms`) | Free-text fields without a maximum length and a free-form JSON field on staff-only endpoints | Deferred | Choosing limits changes the API; needs a team decision. Staff-only, so the exposure is limited to authenticated staff |
| 4–13 | bandit B101 `assert_used` | Low | `apps/core-backend/outbox/publisher.py:126,142`; `apps/ticketing-service/outbox/publisher.py:130,146`; `apps/ticketing-service/tickets/services.py:226,241,243,423`; `apps/ticketing-service/tickets/validity.py:88,131` | `assert` used for internal invariants | Accepted | Type-narrowing invariants, not input or permission checks; the images do not run Python with `-O` |
| 14–19 | bandit B110 `try_except_pass` | Low | `apps/core-backend/outbox/publisher.py:232,237`; `apps/ticketing-service/outbox/publisher.py:236,241`; `apps/notification-service/notifications/events/consumer.py:228,234` | Exceptions ignored | Accepted | Best-effort closing of AMQP channels/connections during shutdown |
| 20–24 | bandit B105 `hardcoded_password_string` | Low | `apps/core-backend/config/settings.py:44`; `simulators/payment-sim/payments/services.py:69,72,85,95` | Possible hard-coded password | False positive | An empty DB password allowed only when `DEBUG` is true; simulator test-token names (`sim_error`, `sim_decline`, …) |
| 25 | bandit B106 `hardcoded_password_funcarg` | Low | `apps/core-backend/accounts/models.py:26` | Possible hard-coded password | False positive | The `argon2$argon2id$` prefix of a database check constraint |
| 26 | Semgrep `subprocess-injection` | ERROR (rule level) | `contracts/check_payment_contract.py:138` | `subprocess.run` with data from a request | False positive | Fixed argument list, no shell; the data goes through stdin of a local contract check script |
| — | pip-audit | — | 7 Python projects (3 from `uv.lock`, 4 resolved from `pyproject.toml`) | 0 known vulnerabilities | — | — |
| — | npm audit | — | `apps/web/package-lock.json` | 0 vulnerabilities (all severities) | — | — |
| — | Trivy | — | 3 `uv.lock` files and `apps/web/package-lock.json` | 0 vulnerabilities (all severities) | — | — |
| 27 | ZAP 20020 nginx Version with Known Vulnerabilities | High | `apps/web/Dockerfile` (runner base `nginx-unprivileged:1.28-alpine`, nginx 1.28.2) | 31 known nginx CVEs (4 high); the 1.28 branch gets no new images | **Fixed, partly** | Base moved to `nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b…8f1e` (team choice of mainline). ZAP re-run: 10 known CVEs (3 high) left, see finding 28 |
| 28 | ZAP 20020 (re-run) | High | nginx 1.31.7 | CVE-2026-113425 (mail proxy), CVE-2026-118899 (request body over TLS 1.3), CVE-2026-123007 (HTTP/2 flow control); fixed upstream in 1.31.9+/1.30.7+, but no `nginx-unprivileged` image newer than 1.31.7 is published | Accepted, follow-up | Not reachable in our configuration: `nginx -T` shows only `listen 8080` plain HTTP/1.1, no `ssl`, `http2`, `quic`, `proxy_protocol` or `mail` (TLS ends at Traefik). The official `nginx:1.31.10-alpine` image is patched but runs as root (conventions.md requires non-root). Bump when the unprivileged image is published |
| 29 | ZAP 10055 CSP: Failure to Define Directive with No Fallback | Medium | `apps/web/nginx.conf` | The CSP lacks directives without a `default-src` fallback (`form-action`, `base-uri`) | Deferred | Not high/critical; a two-directive addition for a follow-up |
| 30 | ZAP 90004 COEP/COOP/CORP missing; 10063 Permissions-Policy not set | Low | `apps/web/nginx.conf` | Missing isolation headers | Deferred | Low; header additions for the same follow-up |
| 31 | ZAP 10036 Server header leaks version | Low | `apps/web/nginx.conf` | `Server: nginx/<version>` | Deferred | Low; `server_tokens off` in the same follow-up. Note: hiding the version does not remove findings 27/28 |
| 32 | Trivy image scan (local, not in CI) | 1 CRITICAL / 26 HIGH | web runner base `nginx-unprivileged:1.31.7-alpine` (OS packages) | Alpine package vulnerabilities; 0 in nginx itself by Trivy's data (before the fix: 9 CRITICAL / 96 HIGH) | Recorded, follow-up (team decision) | Base-image pinning, rebuild cadence and CI image scanning are a separate task |
| 33 | Trivy image scan (local, not in CI) | 2 CRITICAL / 33 HIGH (24 without a fix yet) | `python:3.13-slim-bookworm` (core-backend, ticketing-service, notification-service, payment-sim) | OS and bundled-package vulnerabilities; the base is pinned by tag only, not by digest as conventions.md requires | Recorded, follow-up (team decision) | Same follow-up as finding 32 |

Finding 1 has no scanner severity: it is an input validation gap (NFR-055) that turned client errors into server
errors. The 500 body was the generic error shape, so nothing internal leaked.

## NFR-055 tests

Each service got one test module in its existing layout, every test marked `@pytest.mark.req("NFR-055")`.
They cover wrong types, missing fields, extra fields, over-long strings, SQL and script text, unparseable JSON,
missing and forged tokens, wrong role and another passenger's resources. Rejections must use the standard error
shape (or payment-sim's contracted shape) and contain no stack trace or internals (`Traceback`, `File "`,
`django.`, `psycopg`, `sqlite`, `IntegrityError`, `SELECT `). Extra fields are asserted as **never applied**
(id, owner, role, status, author, price), not as 400. SQL and script text in free-text fields is accepted and
stored verbatim as data, returned only as JSON.

| Service | Module | Tests | Endpoints |
|---|---|---|---|
| core-backend | [test_nfr055_input_validation.py](../../apps/core-backend/common/tests/test_nfr055_input_validation.py) | 48 | `auth/register`, `auth/login`, `staff/lines`, `staff/stops`, `staff/disruptions` |
| ticketing-service | [test_nfr055_input_validation.py](../../apps/ticketing-service/purchases/tests/test_nfr055_input_validation.py) | 41 | `purchases`, `purchases/<id>`, `tickets/<id>`, `validations`, `staff/ticket-types` |
| notification-service | [test_nfr055_input_validation.py](../../apps/notification-service/common/tests/test_nfr055_input_validation.py) | 36 | `subscriptions`, `subscriptions/<id>`, `preferences`, `preferences/<channel>`, `inbox/<id>/read`, `inbox/read-all` |
| payment-sim | [test_nfr055_input_validation.py](../../simulators/payment-sim/payments/tests/test_nfr055_input_validation.py) | 20 | `payments` |

The A-14 profile endpoint (identity fields not editable) does not exist in core-backend yet; registration was
tested instead for client-supplied `role`, `status` and `id`.

Results with each service's CI command (2026-12-07):

| Service | Command | Result |
|---|---|---|
| core-backend | `uv run --group dev pytest -m "not integration and not system"` | 210 passed |
| ticketing-service | CI command on PostgreSQL 17 with the CI environment | 208 passed, 1 skipped (RabbitMQ test without broker); the NFR-055 module alone on SQLite after a later tightening: 41 passed |
| notification-service | `uv run --group dev pytest -m "not integration and not system"` | 142 passed, 2 deselected |
| payment-sim | CI command with the CI environment | 27 passed |

## ZAP baseline

Passive `zap-baseline.py` (spider 1 minute) from `zaproxy/zap-stable@sha256:d0fa70b1…437c` (ZAP 2.17.1) on the
disposable MET-83 stack's network. Targets go through the web app's same-origin proxy, which the browser also uses
(nginx sets `Host: localhost`): `http://web:8080/`, `/api/core/v1/lines`, `/api/ticketing/v1/ticket-types`,
`/api/notifications/v1/inbox`. Before each scan the MET-83 scenario itself passed (purchase -> payment -> AMQP ->
inbox, browser flow). The stack, images, volumes and networks were removed afterwards.

[tests/system/zap_baseline.py](../../tests/system/zap_baseline.py) reuses `demonstrate()` from
[run_distributed_architecture.py](../../tests/system/run_distributed_architecture.py) through a new optional
`after` hook (default `None`, so the runner's own behaviour is unchanged), because the runner keeps its setup and
teardown inside one function and could not be reused otherwise.

| Run | Reports | High | Medium | Low | Informational |
|---|---|---|---|---|---|
| Before the fix (2026-12-07 12:14 UTC, nginx 1.28.2) | [nfr-055-zap/](nfr-055-zap/) | 20020 nginx known vulnerabilities (31 CVEs) | 10055 CSP | 90004 COEP/COOP/CORP, 10063, 10036 | 10109, 10049 |
| After the fix (2026-12-07 12:46 UTC, nginx 1.31.7) | [nfr-055-zap-after-fix/](nfr-055-zap-after-fix/) | 20020 nginx known vulnerabilities (10 CVEs) | 10055 CSP | 90004 COEP/COOP/CORP, 10063, 10036 | 10109, 10049 |

Each directory holds `zap-<target>.html|json|md` per target, `zap.yaml`, and the MET-83 runner's
`stack-evidence.json` and screenshot. The alerts are the same on all four targets, because they come from the
shared nginx front end. ZAP reported no injection, cross-site scripting, information-disclosure or cookie alerts
on the API paths it reached (passive rules only).

## Limitations

- No penetration test and no active ZAP scan; the baseline only observes responses passively.
- The stack scanned is the disposable local MET-83 Compose stack, not the dev VM or production; TLS, Traefik and
  Swarm settings of the real environments were not scanned.
- core-backend, notification-service, disruption-sim and validator-sim have no `uv.lock`: CI's Trivy step cannot
  scan their dependencies, and the local pip-audit result depends on what resolved on 2026-12-07.
- Results depend on advisory databases and rules downloaded on the dates above.
- The web app (`apps/web`) was covered only by npm audit, Trivy and the ZAP baseline; it has no unit-level security tests.
- The ZAP baseline reached unauthenticated pages and API responses only; no authenticated ZAP context was configured.
- CI scans dependency lockfiles, not container images; findings 32 and 33 come from a local image scan.

## Open points

| Point | Owner |
|---|---|
| Add `uv.lock` for core-backend, notification-service, disruption-sim and validator-sim so CI can scan them | Not assigned here: `docs/process/working-agreement.md` (MET-168) is not on this branch's base |
| Maximum lengths for `Disruption.description`, `TicketType.description` and a shape/size rule for `TicketType.terms` (finding 3) | Team decision |
| Align payment-sim's error shape with the platform shape (finding 2) | Follow-up issue |
| Make `security` a required check and decide whether `build-images` should wait for it | Team decision |
| Move the web image to `nginx-unprivileged` ≥ 1.31.9 when published (finding 28) | Follow-up issue |
| CSP `form-action`/`base-uri`, isolation and Permissions-Policy headers, `server_tokens off` (findings 29–31) | Follow-up issue |
| Base-image policy: digest pinning for `python:3.13-slim-bookworm`, rebuild cadence, CI image scanning with `--ignore-unfixed` (findings 32–33) | Follow-up issue (team decision) |
