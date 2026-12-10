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

## External traffic over TLS (NFR-052)

Linear: MET-115. Requirement: NFR-052 (Must): all external traffic uses TLS. Decisions given with the ticket: TLS
terminates at the web nginx, the single external entry point. Certificate and key are the Swarm secrets
`web_tls_cert` and `web_tls_key`; `scripts/infra/setup-dev-host.sh` creates a self-signed pair only when both are
missing. No Let's Encrypt. Status: proposed with the implementation in the same pull request.

| ID | Task | Done when |
|---|---|---|
| T-09 | Guards first: `tests/deployment/test_nfr052_tls.py` (`@pytest.mark.req("NFR-052")`) for the items below | the guards fail before the change and pass after it |
| T-10 | `apps/web/nginx-tls.conf`: `listen 8443 ssl`, certificate and key from `/run/secrets/web_tls_*`, `ssl_protocols TLSv1.2 TLSv1.3` only, ECDHE AEAD ciphers only. `apps/web/nginx.conf`: HSTS over HTTPS; with TLS on, plain HTTP answers 308 to `https://` for everything except `/health/*`; every `/api/*` location, including `/api/ticketing/` for validators, is served on both listeners by the same server | guards pass; one throw-away container proves 200 over HTTPS, 308 over HTTP, 200 on `/health/live` over HTTP, TLS 1.1 refused (`docs/testing/nfr-052-tls/live-check.txt`) |
| T-11 | `apps/web/docker-entrypoint.d/40-web-tls.sh` enables the TLS listener only when both secret files are mounted. `WEB_TLS=required` stops the container when they are missing; one file without the other always stops it. Without certificates (system tests, local compose) the image serves plain HTTP as before | script cases pass in the guard tests |
| T-12 | `deploy/stack/dev.yml`: web publishes `8443:8443` next to `8080:8080`, sets `WEB_TLS=required`, mounts both secrets (mode 0400, uid 101). `prod.override.yml` publishes nothing more; it cannot remove dev's direct API ports (8000–8003): a Compose override merges port lists (evidence: `docs/testing/nfr-052-tls/stack-override-ports.txt`), recorded as a limitation | guard pins the published ports of dev and prod |
| T-13 | `setup-dev-host.sh` creates `web_tls_cert` + `web_tls_key` as one self-signed pair (SANs `DNS:metro.dei.uc.pt`, `IP:10.17.0.81`, overridable) only when both are missing | guard pins the pair handling |
| T-14 | `scripts/deploy/check-tls.sh`: HTTPS answers (CA-pinned when a CA file is given), TLS 1.2+ negotiated, TLS 1.1 refused, certificate not expiring within N days, HSTS present, HTTP answers 308 to `https://`, `/health/live` stays plain HTTP. Optional step in `deploy-dev` | script exists and is wired |
| T-15 | `docs/testing/nfr-052-tls.md` and the evidence log row | written |
| T-16 | PR #148 review: `scripts/deploy/smoke_check.py` follows one 308 from the web's HTTP port to `https://` on the same host (CA via `SMOKE_CA_FILE`, otherwise "TLS not verified"); other redirects fail. Tests first in `tests/pipeline/test_nfr073_smoke_rollback.py` | the new tests fail before the change (the web checks got 308) and pass after it |
