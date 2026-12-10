# Tasks — local CI gate runner (scripts/ci-check.sh)

Requirements: NFR-080 (unit tests per component), NFR-081 (integration tests on real dependencies),
NFR-083 (deployed interface contracts), NFR-084 (static analysis and quality checks),
NFR-054 (secrets outside source control), NFR-055 (security tests).
Why: PRs failed in CI on gates that were not run before pushing (contracts in MET-91, gitleaks in MET-84/MET-118,
environment leaking between components). The runner mirrors `.github/workflows/ci.yml`; CI stays the authority.

| ID | Task | Done when |
|---|---|---|
| T-01 | Run ruff, the contracts job (including occupancy-service and ticket-validated), deployed-contracts pytest guards, commit trailers and gitleaks with the commands of ci.yml | each is a gate in the summary |
| T-02 | Run the tests of each changed component in a clean environment; ticketing on throw-away postgres:17 and occupancy on throw-away postgres:17 + rabbitmq:4 with dummy secrets, plus `makemigrations --check` | no env leaks between components; containers and temp files removed |
| T-03 | Run the `security` job (bandit, Trivy) with the CI thresholds; Trivy via Docker when the CLI is missing | both are gates in the summary |
| T-04 | A missing scanner is SKIP and fails the run unless `--allow-skip`; never print "All gates passed" after a skip | exit 1 without the flag |
| T-05 | AGENTS.md states what the script runs and does not run (full-stack Compose deployed-contracts, image build, deploy) | text matches the script |
| T-06 | Run the NFR-084 gate self-test (`tests/quality`) and use the ruff version pinned in ci.yml (MET-133) | gate in the summary; `tests/quality` checks the pin matches |

## MET-130 — NFR-081 integration gates on real dependencies

Linear: MET-130. Requirement: NFR-081 (Must). Scope: CI (`.github/workflows/ci.yml`), this runner
(`scripts/ci-check.sh`) and the dev runner (`scripts/ci/run-dev-integration.sh`) run the integration tests of
core-backend, notification-service and ticketing-service against real PostgreSQL, RabbitMQ and payment-sim, with the
dev versions from `deploy/stack/dev.yml`. Unit steps and coverage gates do not change.
Status: proposed with the implementation in PR #136; approval is the code-owner review of that PR. Not approved
until a code owner approves it there.

| ID | Task | Done when |
|---|---|---|
| T-07 | core-backend outbox integration tests on postgres:17 and rabbitmq:4.3-management: relay with publisher confirms, mandatory routing, `skip_locked`, database constraints, and a fast, clear failure when the database or broker is unreachable | `apps/core-backend/outbox/tests/test_nfr081_integration.py` passes on real dependencies; a missing dependency fails with a message, never skips |
| T-08 | CI service containers: test-core gains postgres:17 and rabbitmq:4.3-management; test-ticketing gains rabbitmq:4.3-management and a real payment-sim; test-notification runs every integration test, including the cross-service relay test | each integration step fails on any skip; throw-away secrets live under `$RUNNER_TEMP/secrets` |
| T-09 | This runner mirrors the three integration gates of T-08 on throw-away containers | gates in the summary; containers and temp files removed |
| T-10 | Image guard: CI, this runner and the dev runner use the dependency images of `deploy/stack/dev.yml` | `tests/pipeline/test_nfr081_dependency_versions.py` fails on any drift |
| T-11 | Evidence: `docs/testing/nfr-081-integration-tests.md` with observed results and limitations (unit suites of core and notification still on SQLite; images pinned by tag, not digest) | doc and `docs/ai-evidence/log.csv` rows exist |
