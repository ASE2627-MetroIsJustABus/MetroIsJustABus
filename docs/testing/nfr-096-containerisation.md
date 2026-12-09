# NFR-096 — Containerised components and supporting services

> **NFR-096 (Must)** All components and supporting services (database, broker, etc.) shall be containerised.

Spec: [.ai/sdd/specs/containerisation/](../../.ai/sdd/specs/containerisation/requirements.md) (criteria CZ-01..09).
Environment: [deploy/compose/](../../deploy/compose/README.md). Raw evidence of the run below:
[nfr-096-containerisation.json](nfr-096-containerisation.json).

## What was changed

| Gap found | Change |
|---|---|
| validator-sim and disruption-sim had no container definition | New multi-stage, non-root Dockerfiles with a CLI entrypoint (`simulators/*/Dockerfile`). |
| CI built 5 of 8 component images (no web, validator-sim, disruption-sim) | `build-images` builds all 8; web uses its `runner` target. |
| Python base images pinned by tag only (conventions.md asks for tag and digest) | Pinned by digest in all Python Dockerfiles. |
| No definition started the whole system: the dev stack has no RabbitMQ, occupancy-service, web or worker roles, the MET-83 test compose has no occupancy-service and no database persistence | `deploy/compose/compose.yml`: every component role, PostgreSQL ×4, RabbitMQ, Mailpit; health-gated start, migration jobs, per-database and broker networks, named volumes, file secrets. |
| No check that new components stay containerised | Static guards (`tests/deployment/`) in CI and `ci-check.sh`; CI job `containerisation` starts and verifies the environment and uploads the evidence. |

## Inventory

| Kind | Containers (image) |
|---|---|
| Application components | core-backend (`core-api`, `core-relay`), ticketing-service (`ticketing-api`, `ticketing-relay`, `ticketing-reconciler`), notification-service (`notification-api`, `notification-consumer`), occupancy-service (`occupancy-api`, `occupancy-consumer`, `occupancy-sync`), web (`web`), payment-sim (`payment-sim`), validator-sim and disruption-sim (on demand) |
| One-shot jobs | `core-migrate`, `ticketing-migrate`, `notification-migrate`, `occupancy-migrate`, `payment-sim-migrate` |
| Supporting services | `core-db`, `ticketing-db`, `notification-db`, `occupancy-db` (postgres:17, digest-pinned), `rabbitmq` (rabbitmq:4.3-management, digest-pinned), `mailpit` (axllent/mailpit:v1.29, digest-pinned) |
| Persistence (named volumes) | `core-db-data`, `ticketing-db-data`, `notification-db-data`, `occupancy-db-data`, `rabbitmq-data`, `payment-sim-data`, `mailpit-data` |
| Networks | `core-data`, `ticketing-data`, `notification-data`, `occupancy-data`, `broker`, `services`, `mail` (all `internal`); `edge`, `rabbitmq-ui`, `mailpit-ui` (for ports bound to 127.0.0.1) |

## Observed results

### Static guards — `tests/deployment/test_nfr096_containerisation.py`

Written before the fixes. First run: **3 failed, 41 passed** (`build-images` did not build web, validator-sim,
disruption-sim). After the changes: **44 passed** (later extended with the broker/UI network assertion, still 44
passed). Command: `uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/deployment -q`.

### Full environment — `tests/system/run_containerised_environment.py`

Run on 2026-12-09 at commit `dde6d14` (clean tree), Docker Engine 29.9.3, Compose 5.7.1, in a Linux cloud sandbox.
Result: **pass, 85 checks passed, 0 failed.** Time to start everything with images present: 35.7 s first start,
38.0 s after `down`.

| Check | Observed |
|---|---|
| 5 migration jobs | each `exited`, exit code 0, before their roles started; again after the restart (no migrations to apply) |
| 5 HTTP roles, web, 4 databases, RabbitMQ | `running` and `healthy` (first start and after restart) |
| 6 worker roles, Mailpit | `running`; no worker restarted during a 30 s window (relays and consumers exit when they lose the broker) |
| `/health/ready` inside core-api, ticketing-api, notification-api, occupancy-api, payment-sim | 200 |
| web | `/health/live` 200 on 127.0.0.1:8080; `/api/core/v1/lines` proxied to core-api: 200 `{"next":null,"previous":null,"results":[]}` |
| Owner → own database (4) | reachable |
| Other service → foreign database (ticketing→core, core→ticketing, occupancy→notification, notification→occupancy, payment-sim→ticketing, web→core) | not reachable (name does not resolve) |
| Relay/consumer → RabbitMQ | reachable; core-api, ticketing-api and web → RabbitMQ not reachable |
| validator-sim, disruption-sim | `--help` exits 0 as containers; validator-sim → ticketing-api with the device token: `This validator was not found.` (authenticated, rejected because no validator is seeded) |
| Persistence across `down` + `up` (volumes kept, 0 containers left after `down`) | marker row in each of the 4 PostgreSQL databases read back; RabbitMQ durable queue with 1 persistent message kept; payment-sim volume file kept; Mailpit message kept |
| Teardown | `down -v`: no containers or volumes of the run left |

### Local CI gates — `scripts/ci-check.sh`

At the evidence commit, every gate passed: ruff, contracts, deployed-contract guards, containerisation guards,
commit trailers, gitleaks 8.30.1, bandit, Trivy 0.77.0, and the tests of all components (metro_common 11, disruption-sim 3,
payment-sim 42, core-backend 254, notification-service 177, ticketing-service 302 and
occupancy-service 42 passed, `makemigrations --check` clean). Sandbox notes: the script ran from a scratch copy
that also kept the sandbox CA variables in its clean environment. The occupancy gate was run by hand with the
script's command and environment, because the script's RabbitMQ readiness probe can crash the broker before it has
written its Erlang cookie (a pre-existing race, reported separately).

The first local run found a real defect: RabbitMQ was attached to the shared `edge` network only to publish its
management port, which made the broker reachable from the APIs. It now has its own single-member `rabbitmq-ui`
network (same for Mailpit), and the guard asserts it.

## Limitations (unresolved)

1. **Images in the local run were built from a copy with one sandbox-only change.** The sandbox intercepts TLS, so
   pip/uv/npm in the `builder`/`dependencies` stages could not verify PyPI/npm. Those stages of a scratch copy got
   the sandbox CA; runtime stages and all committed files were unchanged. A plain `docker compose build` of the
   committed Dockerfiles is first exercised by the CI `containerisation` and `build-images` jobs; their results are
   still to be recorded here once the PR runs.
2. **The dev Swarm stack (`deploy/stack/dev.yml`) still lacks RabbitMQ, occupancy-service, web and the worker
   roles**, and core-backend still migrates at start-up there. Adding them needs new Swarm secrets created on the
   dev VM by a team member, so it is left to the deployment work (NFR-097, MET-147) rather than risk breaking
   `deploy-dev`. NFR-096 is met by the container definitions and the documented environment; deploying them all to
   dev is not claimed here.
3. **One RabbitMQ user (`metro`) for all services**, as in the MET-83 test environment; per-service users and
   permissions are not configured.
4. **disruption-sim's scenario needs a staff account in core-backend** (A-02); the environment does not create it.
   Only `--help` was run for disruption-sim.
5. **Local credentials are world-readable files in a private (0700) folder**, because the containers run as
   different users. Acceptable for throw-away local values only; dev uses Swarm secrets.
6. **Ingress/TLS (Traefik) and observability services** are not in the repository yet and therefore not
   containerised here.
7. **PostgreSQL 17** is used, as in the dev stack and CI, although tech-stack.md names 18.

## Reproduce

```bash
uv run --no-project --python 3.13 --with pytest --with pyyaml python -m pytest tests/deployment -q
```

```bash
uv run tests/system/run_containerised_environment.py --evidence docs/testing/nfr-096-containerisation.json
```
