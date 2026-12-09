# NFR-003: independently buildable, deployable and restartable components

NFR-003 says: "Each component shall be independently buildable, deployable and restartable." This page has three
parts:
- the build, deploy and restart procedure for each component;
- a live demonstration for ticketing-service (MET-85, 2026-12-08);
- links to the MET-84 evidence for supporting components.

Sources: `.github/workflows/ci.yml` (`build-images`, `deploy-dev`), `deploy/stack/dev.yml` (Swarm stack `metro`),
`tests/system/distributed-architecture.compose.yml` (local MET-83 stack) and each component's Dockerfile.

## Procedures per component

In the commands, the values are:
- `<repo>`: the lowercase GitHub repository;
- `<sha>`: the commit;
- `<p>`: the local compose project. Local commands are run with the MET-83 compose file and generated inputs, as
  `run_distributed_architecture.py` does.

Builds use the repository root as the build context, as CI does. Each component has its own Dockerfile.

| Component | Build (own Dockerfile) | Image tag in CI | Deploy: dev Swarm / local compose | Restart | Migrations | Depends on at start (health/readiness) |
|---|---|---|---|---|---|---|
| core-backend (API) | `docker build -f apps/core-backend/Dockerfile .` | `ghcr.io/<repo>/core-backend:<sha>` | `docker service update --image ghcr.io/<repo>/core-backend:<sha> metro_core-backend` / `docker compose -p <p> up -d --no-deps core-api` | `docker service update --force metro_core-backend` / `docker compose -p <p> restart core-api` | In the dev service command: `migrate --noinput && exec gunicorn` (dev.yml) | `core-db`. Docker `HEALTHCHECK` on `/health/live`; `/health/ready` checks the database. |
| core outbox relay (`core-relay`) | Same image as core-backend | Same as core-backend | **Not in dev.yml (MET-147).** Local: `docker compose -p <p> up -d --no-deps core-relay` | `docker compose -p <p> restart core-relay` | None (uses core's schema) | `core-db`, RabbitMQ. If the broker is lost it exits non-zero and `restart: unless-stopped` restarts it (NFR-012). |
| ticketing-service (API) | `docker build -f apps/ticketing-service/Dockerfile .` | `ghcr.io/<repo>/ticketing-service:<sha>` | `docker service update --image ghcr.io/<repo>/ticketing-service:<sha> metro_ticketing-service` / `docker compose -p <p> up -d --no-deps ticketing-api` | `docker service update --force metro_ticketing-service` / `docker compose -p <p> restart ticketing-api` | A separate `replicated-job` runs `migrate --noinput` with the new image before the stack update (deploy-dev, MET-137) | `ticketing-db`; payment-sim is called per request, not at start. `HEALTHCHECK` on `/health/live`; `/health/ready` checks the database. |
| ticketing outbox relay (`relay`) | Same image as ticketing-service | Same as ticketing-service | **Not in dev.yml (MET-147).** Local: `docker compose -p <p> up -d --no-deps relay` | `docker compose -p <p> restart relay` | None (uses ticketing's schema) | `ticketing-db`, RabbitMQ. Exits non-zero on a lost broker and is restarted (NFR-012). |
| notification-service (API) | `docker build -f apps/notification-service/Dockerfile .` | `ghcr.io/<repo>/notification-service:<sha>` | `docker service update --image ghcr.io/<repo>/notification-service:<sha> metro_notification-service` / `docker compose -p <p> up -d --no-deps notification-api` | `docker service update --force metro_notification-service` / `docker compose -p <p> restart notification-api` | **No step in dev.yml or deploy-dev.** Locally the runner runs `docker compose run --rm notification-api python manage.py migrate --noinput`. | `notification-db`. `HEALTHCHECK` on `/health/live`. |
| notification consumer (`notification-consumer`) | Same image as notification-service | Same as notification-service | **Not in dev.yml (MET-147).** Local: `docker compose -p <p> up -d --no-deps notification-consumer` | `docker compose -p <p> restart notification-consumer` | None | `notification-db`, RabbitMQ. Exits non-zero on a lost connection and is restarted (NFR-012). |
| occupancy-service (API + consumer) | `docker build -f apps/occupancy-service/Dockerfile .` | `ghcr.io/<repo>/occupancy-service:<sha>` (built in CI, **not pulled by deploy-dev**) | **Not in dev.yml (MET-147)** and not in the MET-83 compose file | Not defined | `python manage.py migrate` (no deploy step yet) | Its own PostgreSQL and RabbitMQ (CI job `test-occupancy`). `HEALTHCHECK` in its Dockerfile. |
| payment-sim | `docker build -f simulators/payment-sim/Dockerfile .` | `ghcr.io/<repo>/payment-sim:<sha>` | `docker service update --image ghcr.io/<repo>/payment-sim:<sha> metro_payment-sim` (`order: stop-first`, because SQLite is never opened by two tasks) / `docker compose -p <p> up -d --no-deps payment-sim` | `docker service update --force metro_payment-sim` / `docker compose -p <p> restart payment-sim` | **No step in dev.yml or deploy-dev.** Locally the runner runs `migrate` with `compose run --rm`. | Its SQLite volume (`payment-sim-data`). `HEALTHCHECK` on `/health/live`. |
| web (passenger UI, nginx) | `docker build -f apps/web/Dockerfile --target runner .` | **Not in the CI `build-images` matrix** | **Not in dev.yml (MET-147).** Local: `docker compose -p <p> up -d --no-deps web` | `docker compose -p <p> restart web` | None | None to start: nginx resolves backends per request (MET-84). `HEALTHCHECK` on `/health/live`. |
| validator-sim | No image: a uv CLI (`cd simulators/validator-sim && uv run validator-sim ...`) | None | Not deployed: run on demand against ticketing-service | Not applicable (one-shot process) | None | ticketing-service reachable, and a validator token (`--token`, `VALIDATOR_SIM_TOKEN` or `VALIDATOR_SIM_TOKEN_FILE`) |
| disruption-sim | No image: a uv CLI (`cd simulators/disruption-sim && uv run disruption-sim ...`) | None | Not deployed: run on demand against core-backend | Not applicable (one-shot process) | None | core-backend reachable, and a staff password (`--password` or `DISRUPTION_SIM_STAFF_PASSWORD`) |

Shared infrastructure, not components of this requirement:
- the PostgreSQL services (`core-db`, `ticketing-db`, `notification-db`, `postgres:17`);
- RabbitMQ (local only; not in dev.yml).

`deploy-dev` deploys the whole stack with `docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro`.
Swarm then updates only services whose spec changed. On a push to main, all four app images get a new `<sha>` tag,
so all four are rolled. A single component is updated with the `docker service update --image` command above.

## Live demonstration: ticketing-service alone

Script: [`tests/system/run_independent_ticketing.py`](../../tests/system/run_independent_ticketing.py).
- It runs on the disposable local MET-83 stack, through `run_distributed_architecture.demonstrate()`.
- It uses the new optional `on_stack(project, dc)` hook. The hook receives the runner's own `docker compose`
  command, so a single service can be recreated with the generated inputs. The existing `after(project)` hook is
  unchanged.
- Evidence: [`nfr-003-independent-components/results.json`](nfr-003-independent-components/results.json),
  project `met83-7d0988926c69`, revision `03f3849`, 2026-12-08 15:59–16:00 UTC.

```powershell
uv run tests/system/run_independent_ticketing.py --out docs/testing/nfr-003-independent-components
```

| Step | Command | Ticketing result | Every other container |
|---|---|---|---|
| 1. Build | `docker build --label org.metroisjustabus.nfr003-build=<uuid> --file apps/ticketing-service/Dockerfile --tag met83/ticketing:<tag> <snapshot>` | Image id `sha256:c8a5205451fa…` → `sha256:8d1893c3e848…` (2.5 s). The running container is untouched. | unchanged; all checks 200 |
| 2. Deploy | `docker compose up -d --no-deps ticketing-api` | New container `cd280b980aa9` → `5b3e797ee0be` on the new image; ready in 5.6 s | unchanged; all checks 200 |
| 3. Restart | `docker compose restart ticketing-api` | Same container and image. Start time 15:59:44.03 → 15:59:54.11; ready in 5.0 s | unchanged; all checks 200 |

After each step these checks answered 200:
- `/health/ready` of core-api, ticketing-api, notification-api and payment-sim;
- web `/health/ready`;
- `GET /api/ticketing/v1/ticket-types` through the unchanged web container.

Image id and start time, before → after all three steps (from `summary` in the JSON):

| Container | Image id | Started at (UTC) |
|---|---|---|
| core-api | `775f4957d466` → same | 15:58:20.477 → same |
| core-relay | `775f4957d466` → same | 15:58:43.500 → same |
| notification-api | `ebd7d0d77d02` → same | 15:58:20.849 → same |
| notification-consumer | `ebd7d0d77d02` → same | 15:58:20.254 → same |
| payment-sim | `74def4ae45ae` → same | 15:58:20.682 → same |
| web | `f50ffc8b1323` → same | 15:58:20.071 → same |
| relay (ticketing) | `c8a5205451fa` → same | 15:58:43.331 → same |
| core-db / ticketing-db / notification-db | `97fb53376be3` → same | unchanged |
| rabbitmq | `188a8aa3939d` → same | 15:57:52.608 → same |
| **ticketing-api** | `c8a5205451fa` → **`8d1893c3e848`** | 15:58:21.063 → **15:59:54.111** |

Notes:
- The ticketing relay uses the same image tag as `ticketing-api` but was deliberately not redeployed. It kept the
  old image id, which shows that recreating one role does not touch another. In a real release the relay is part of
  the ticketing component and would be updated with it.
- The runner itself is unchanged apart from the optional hook. Its own stack evidence (with a SHA-256 source manifest
  that gitleaks reports as generic keys) was written to a temporary folder outside the repository.

## Supporting components (acceptance 3): MET-84 evidence

MET-84 (NFR-002) already showed that a supporting service can be built and redeployed on its own while the others
keep their identities and keep working. It is not repeated here:
- Procedure and results: [nfr-002-component-boundaries.md](nfr-002-component-boundaries.md). It describes
  `run_distributed_architecture.py --verify-independence`, which:
  - builds only ticketing;
  - recreates only its API on a new IP address;
  - checks that the web and core containers and their image identities are unchanged;
  - checks that the catalogue is served through the unchanged web proxy with no nginx reload;
  - completes the browser purchase → payment → RabbitMQ → notification flow afterwards.
- Evidence: [nfr-002-review-fixed-verified.json](nfr-002-review-fixed-verified.json) and
  [nfr-002-review-fixed-verified.png](nfr-002-review-fixed-verified.png).

## Gaps found (not changed here)

- **Not in `deploy/stack/dev.yml` yet (MET-147):** the relays, the notification consumer, occupancy-service, web and
  RabbitMQ. They are independently buildable and restartable only on the local stack today.
- **No migration step in dev** for notification-service or payment-sim. Only core-backend (in its command) and
  ticketing-service (a replicated job) migrate on deploy.
- web is not built in CI on this branch: it is not in `build-images` and has no test job yet (MET-129 adds `test-web`).
- occupancy-service is built in CI but not pulled or deployed by `deploy-dev`.
