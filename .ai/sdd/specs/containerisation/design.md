# Design — Containerised components and supporting services (NFR-096)

## Inventory

| Component / service | Image | Roles in `deploy/compose/compose.yml` | State |
|---|---|---|---|
| core-backend | `apps/core-backend/Dockerfile` | `core-migrate` (job), `core-api`, `core-relay` | `core-db` |
| ticketing-service | `apps/ticketing-service/Dockerfile` | `ticketing-migrate` (job), `ticketing-api`, `ticketing-relay`, `ticketing-reconciler` | `ticketing-db` |
| notification-service | `apps/notification-service/Dockerfile` | `notification-migrate` (job), `notification-api`, `notification-consumer` | `notification-db` |
| occupancy-service | `apps/occupancy-service/Dockerfile` | `occupancy-migrate` (job), `occupancy-api`, `occupancy-consumer`, `occupancy-sync` | `occupancy-db` |
| web | `apps/web/Dockerfile` (target `runner`) | `web` (nginx, static build + `/api/*` proxy) | none |
| payment-sim | `simulators/payment-sim/Dockerfile` | `payment-sim-migrate` (job), `payment-sim` | `payment-sim-data` (SQLite) |
| validator-sim | `simulators/validator-sim/Dockerfile` (new) | `validator-sim` (profile `simulators`, run on demand) | none |
| disruption-sim | `simulators/disruption-sim/Dockerfile` (new) | `disruption-sim` (profile `simulators`, run on demand) | none |
| PostgreSQL 17 ×4 | `postgres:17@sha256:…` | `core-db`, `ticketing-db`, `notification-db`, `occupancy-db` | `*-db-data` |
| RabbitMQ 4.3 | `rabbitmq:4.3-management@sha256:…` | `rabbitmq` | `rabbitmq-data` |
| Mailpit (A-06) | `axllent/mailpit:v1.29@sha256:…` | `mailpit` | `mailpit-data` |

One image per component; its API, relay, consumer and reconciler roles run the same image with a different
command (tech-stack.md: Images). PostgreSQL stays on 17, like the dev stack and CI, although tech-stack.md names 18.

## Decisions

- **Where:** `deploy/compose/` next to the existing `deploy/stack/dev.yml` (tech-stack.md's `infra/compose/` layout
  was never created; the repository uses `deploy/`). Compose syntax keeps the local file close to the Swarm stack.
- **Same file for local builds and CI images:** `METRO_REGISTRY`/`METRO_TAG` select `ghcr.io/<repo>/<component>:<sha>`
  instead of the default local build, so the images CI pushed can be started unchanged.
- **Migrations** run as one-shot jobs before the roles (`service_completed_successfully`), never at start-up
  (conventions.md, Database). The dev stack still migrates core-backend at start-up; not changed here.
- **Health-gated start:** databases and RabbitMQ have health checks; APIs use the image's `/health/live` check;
  worker roles disable it (no HTTP server) and rely on exiting non-zero plus `restart: unless-stopped` (NFR-012).
- **Networks:** one internal network per database (`<db>-data`) joined only by the owner's roles; `broker` only
  by RabbitMQ, relays and consumers; `services` for API-to-API and simulator calls; `mail` for SMTP. Containers
  that publish a port also need a non-internal network: `edge` (web and APIs), and single-member `rabbitmq-ui` and
  `mailpit-ui`, so publishing a UI does not connect the broker or Mailpit to anything else. Ports bind to 127.0.0.1.
- **Secrets:** `init-local-secrets.sh` writes random values and an RS256 key pair to the git- and docker-ignored
  `deploy/compose/.generated/` (or `METRO_LOCAL_SECRET_DIR`); Compose mounts them under `/run/secrets`. RabbitMQ
  has no `*_FILE` variables, so its default user comes from a mounted `conf.d` file derived from the same password.
- **Persistence:** named volumes; `down` keeps them, `down -v` deletes them. RabbitMQ has a fixed `hostname` so the
  node name, and therefore its data directory, is stable.
- **Simulators** are command-line clients: their images run one command and exit (`HEALTHCHECK NONE`), started with
  `docker compose run --rm`, under the `simulators` profile so `up` does not start them.

## Verification

- Static guards: `tests/deployment/test_nfr096_containerisation.py` (no Docker), in CI and `scripts/ci-check.sh`.
- Runtime: `tests/system/run_containerised_environment.py` builds and starts everything with throw-away credentials,
  checks state, readiness, web→core proxying, network isolation, worker stability, the simulators, then writes
  markers to every database, the broker, the payment-sim volume and Mailpit, runs `down` + `up` and reads them back,
  and removes everything. CI job `containerisation` runs both and uploads the JSON evidence.
