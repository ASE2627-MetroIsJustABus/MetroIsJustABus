# Development and production environments (NFR-095)

Linear: MET-143. NFR-095 (Must): separate development and production environments shall exist. The development
environment includes a self-hosted CI/CD runner able to run integration and system tests.

This page states how the two environments are kept apart: configuration, data, secrets, runners and tests. Values
are names only; no secret value appears here or in git.

**Status (2026-12-09).** The **dev** environment exists: a single-node Docker Swarm on the dev VM with the stack
`metro` ([dev-environment.md](dev-environment.md)) and the self-hosted runner labelled `dev`. The **prod**
environment is not provisioned and has no stack file yet; its deployment and approval gate are MET-141 (NFR-093).
The prod column below is the set of rules MET-141 must meet, not a description of something that runs today.

## Configuration and data boundaries

| Aspect | dev | prod (rules for MET-141) |
|---|---|---|
| Host | dev VM (`10.17.0.81`, `metro.dei.uc.pt`, from `ALLOWED_HOSTS` in `dev.yml`) | a separate VM; never the dev VM ([tech-stack.md](../../.ai/steering/tech-stack.md), Delivery and Infrastructure) |
| Orchestrator | its own single-node Swarm | its own Swarm; the two Swarms are never joined |
| Swarm node label | `metro.environment=dev` | `metro.environment=prod` |
| Stack definition | [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml), stack name `metro` | its own stack file (MET-141) |
| Deployed by | `deploy-dev` job, push to `main`, GitHub environment `dev` | a separate job and GitHub environment `prod` with required reviewers (MET-141) |
| Images | `ghcr.io/<repo>/<name>:<git sha>` | the same image digest promoted from dev, never rebuilt (conventions.md, NFR-091) |
| Secrets | Swarm secrets created on the dev Swarm (names in `dev.yml`) | Swarm secrets created on the prod Swarm with **newly generated values**; no value is copied from dev |
| Token issuer | `JWT_ISSUER=metro-dev`, dev signing key `core_jwt_private_key` | a different issuer and a different key, so a dev token is rejected by prod and the other way round |
| Persistent data | named volumes of the dev Swarm (`core-db-data`, `ticketing-db-data`, `notification-db-data`, `occupancy-db-data`, `payment-sim-data`, `rabbitmq-data`), local to the dev VM | its own volumes on the prod VM; no shared storage, no volume, dump or restore moved from prod into dev |
| Networks | overlay networks of the dev Swarm; databases on `internal` networks | its own networks; no route from dev services to prod databases or broker |
| Integration and system tests | run on the dev runner against throw-away containers (below) | never run; prod gets smoke checks only (MET-141) |

## The self-hosted dev runner

- **Registration:** a GitHub Actions runner on the dev VM, labels `self-hosted, dev`. The user it runs as can use
  Docker and is a Swarm manager (needed by `deploy-dev`).
- **Jobs that use it** (`.github/workflows/ci.yml`), only on push to `main`, never on pull requests, both with
  GitHub environment `dev`:
  - `deploy-dev`: deploys the stack `metro`.
  - `integration-dev` (MET-143): integration and system tests.
- **First step of `integration-dev`:** [`scripts/ci/check-runner-environment.sh dev`](../../scripts/ci/check-runner-environment.sh).
  It fails unless:
  - the event is not a pull request;
  - this Docker host is an active Swarm node;
  - the node label `metro.environment` is `dev`.

  A runner registered with the wrong labels, for example on a future prod VM, refuses to run the tests.
- **No environment secrets:** the job uses only the workflow's `GITHUB_TOKEN` (read the payment-sim image from GHCR).
  It never reads a Swarm secret of the dev stack.

### What the tests touch

| Step | Dependencies | Isolation | Cleanup |
|---|---|---|---|
| Integration tests ([`scripts/ci/run-dev-integration.sh`](../../scripts/ci/run-dev-integration.sh)): `pytest -m integration` for ticketing-service, notification-service and occupancy-service | PostgreSQL 17, RabbitMQ 4 (non-guest user) and the payment-sim image of the commit, started for this run | Container names and label `metro.ci.run=<run id>`; random ports on `127.0.0.1`; no named volume, Swarm network or Swarm secret; credentials generated per run in a private temporary directory | `docker rm -fv` of the run's containers and their anonymous volumes, and deletion of the credentials, on any exit |
| System tests: `tests/system/run_distributed_architecture.py` (NFR-001), `run_sync_async.py` (NFR-010), `run_call_timeouts.py` (NFR-012), `run_health_metrics.py` (NFR-071), `run_acceptance_e2e.py` (NFR-082) | The whole application, built from the commit, in a Docker Compose project | Random project name; ports only on `127.0.0.1` with random host ports; project-owned networks, volumes and file secrets | `docker compose down --volumes --remove-orphans` of that project, including on failure |

A skipped integration test is not evidence. `scripts/ci/junit_gate.py` fails the job when a component reports a
skip, a failure, an error or no test at all.

On GitHub-hosted CI, the RabbitMQ relay test and the real payment-sim reconciler test of ticketing-service skip,
because `test-ticketing` starts no broker or payment-sim. `integration-dev` runs them, and runs the
notification-service integration tests that GitHub-hosted CI excludes.

The rules are checked on every pull request, without the VM, by
[`tests/system/tests/test_nfr095_environment_separation.py`](../../tests/system/tests/test_nfr095_environment_separation.py)
(in `deployed-contracts`). It checks that:
- the workflow has only `pull_request` and `push` triggers;
- every self-hosted job runs on `[self-hosted, dev]` with environment `dev`, and only on push to `main`;
- `integration-dev` runs the guard first and uses no secret except `GITHUB_TOKEN`;
- `dev.yml` uses issuer `metro-dev`, has no `prod` names and no external volumes;
- the system-test Compose file has no external resources and no non-loopback port;
- the integration script publishes only random loopback ports and names no Swarm resource;
- the guard script and the JUnit gate behave as stated.

## One-time setup on the dev VM (human with VM access)

Label the dev node once. Without the label, `integration-dev` fails at its first step and says why.

```bash
docker node update --label-add metro.environment=dev "$(docker info --format '{{.Swarm.NodeID}}')"
docker node inspect self --format '{{ index .Spec.Labels "metro.environment" }}'   # prints: dev
```

When the prod VM is provisioned (MET-141), label its node `metro.environment=prod`, and register any runner there
without the `dev` label.

The VM also needs, for the runner user:
- Docker with Compose v2;
- `curl`, `openssl` and `python3`;
- free disk for the images the system tests build; `deploy-dev` prunes images older than 24 h.

`uv` is installed by the job (`astral-sh/setup-uv`).

## Open points

- **Prod does not exist yet.** The prod column is not verifiable until MET-141 provisions it. Its host, stack file,
  issuer name and approvers are MET-141 decisions.
- **Shared host resources in dev.** The tests and the dev stack share the dev VM's CPU, memory, disk and the Docker
  daemon. The tests start their own containers and networks but can slow the dev stack while they run. A separate
  runner VM would remove this; not decided.
- **Runner registration is not in the repository.** Ansible provisioning (NFR-097) is planned in tech-stack.md but
  not present. The runner's labels and the node label are set by hand and documented here.
