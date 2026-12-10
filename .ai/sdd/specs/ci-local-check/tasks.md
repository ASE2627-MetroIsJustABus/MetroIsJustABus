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
