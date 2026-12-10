# Tasks — separate environments and the self-hosted dev runner (NFR-095)

Linear: MET-143. Requirement: NFR-095 (Must), with NFR-081 (integration tests on real dependencies) and NFR-082
(system tests). Blocked-by MET-168 (done: working agreement). Production deployment and its approval gate are
MET-141 and are out of scope here (principle 12): this spec only fixes the rules prod must meet.

Status: proposed with the implementation in the same pull request; approval is the code-owner review of that PR.

| ID | Task | Done when |
|---|---|---|
| T-01 | Document the dev/prod configuration and data boundaries (host, Swarm, node label, stack, GitHub environment, images, secrets, issuer, volumes, networks, tests) in `docs/deploy/environments.md` | the page states each boundary; prod items are marked as rules for MET-141 |
| T-02 | `scripts/ci/check-runner-environment.sh dev`: refuse pull-request events, a host that is not an active Swarm node, or a node whose label `metro.environment` is not `dev` | guard tests pass for each case |
| T-03 | `scripts/ci/run-dev-integration.sh`: start throw-away PostgreSQL 17, RabbitMQ 4 and the commit's payment-sim on random loopback ports; run `pytest -m integration` for ticketing, notification and occupancy; remove containers, anonymous volumes and generated credentials on exit | local run: all pass, no container, volume or credential left |
| T-04 | `scripts/ci/junit_gate.py`: fail on any skip, failure, error, missing report or empty run | gate tests pass |
| T-05 | CI job `integration-dev` on `[self-hosted, dev]`, push to `main` only, environment `dev`, after `build-images`: guard, integration tests, system tests (`run_distributed_architecture`, `run_sync_async`, `run_call_timeouts`, `run_health_metrics`), evidence artifact | job defined; first VM run recorded in `docs/testing/nfr-095-self-hosted-runner.md` |
| T-06 | `tests/system/tests/test_nfr095_environment_separation.py` (`req("NFR-095")`) in `deployed-contracts` and `scripts/ci-check.sh` | runs without Docker or VM on every PR |
| T-07 | Link the page from `dev-environment.md`, the working agreement CI table and AGENTS.md | links present |

## Restart after a host reboot (NFR-099, NFR-027)

Added 2026-12-10 at the repository owner's request after a dev VM reboot (disk resize) left every stack service at
0/1: `on-failure` does not replace tasks that a reboot stopped cleanly (exit 0, "Complete"), and Deploy to dev then
failed because the ticketing migrate job could not resolve `ticketing-db`.

| ID | Task | Done when |
|---|---|---|
| T-08 | Guard first: `tests/deployment/test_nfr099_restart_policy.py` requires `restart_policy: condition: any` on every service of `deploy/stack/dev.yml`, no narrower policy in `prod.override.yml`, and the migrate job still `--restart-condition none`. Then switch the stack to `any` and update `docs/deploy/dev-environment.md` | guard failed on `on-failure` (16 services) and passes after the change; runs in the CI job `containerisation` (step "Check container definitions") and `scripts/ci-check.sh` |
