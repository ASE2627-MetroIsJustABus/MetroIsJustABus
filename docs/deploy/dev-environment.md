# Dev environment: operational checklist (NFR-099)

Scope: the shared dev environment.
- Docker Swarm stack `metro` on the dev VM.
- Defined in [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml).
- Deployed by the `deploy-dev` job in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml).

Production promotion (MET-141): [production-promotion.md](production-promotion.md). How dev and prod are kept apart, and what the self-hosted runner's `integration-dev` job
touches: [environments.md](environments.md) (NFR-095, MET-143). This page holds **names only**: no secret value appears in git, in this page, in
the job log or in a service specification.

## How a deploy runs (`deploy-dev`, push to `main`)

1. `build-images` builds and pushes `ghcr.io/<repo>/<name>:<sha>` for core-backend, notification-service,
   occupancy-service, ticketing-service, payment-sim and web (target `runner`).
2. **Pull images**: all six for `<sha>`.
3. **Pre-deploy check**: `bash scripts/deploy/check-dev-environment.sh pre`. It checks that:
   - `REPO` and `TAG` are set;
   - this node is an active Swarm manager;
   - every external secret named in `dev.yml` exists (`docker secret ls`);
   - every `ghcr.io/${REPO}/<name>:${TAG}` image is present.

   It prints names only and fails the job with the list of missing items.
4. **ticketing-service migrations**: a `replicated-job` runs `migrate` with the new image before the stack update
   (MET-137). It joins `metro_ticketing-data`; before the first deploy of this stack version, it joins `metro_default`.
5. **Deploy**: `docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro`.
6. **Post-deploy check**: `bash scripts/deploy/check-dev-environment.sh post`. Within 300 s
   (`POST_TIMEOUT_SECONDS`), every service of `metro` must meet all of these:
   - it has its desired replicas;
   - no update is in progress, and none was rolled back;
   - no container is `unhealthy` or `health: starting`;
   - core-backend, ticketing-service, notification-service, occupancy-service, payment-sim and web answer
     `/health/ready` with 200 from inside each of their running containers (every replica).

   Otherwise the job fails and lists the services that are not ready.

Example: the pre-deploy check run with today's secret list (the ten existing secrets) and only the four old images
present (offline mode, `CHECK_SECRET_NAMES_FILE` / `CHECK_PRESENT_IMAGES_FILE`):

```text
== External secrets named in deploy/stack/dev.yml (names only)
ok       secret core_db_password
...
MISSING  secret occupancy_db_password
MISSING  secret occupancy_secret_key
MISSING  secret rabbitmq_password
MISSING  secret validator_token
== Application images for TAG
...
MISSING  image ghcr.io/example/metro/occupancy-service:0000000
MISSING  image ghcr.io/example/metro/web:0000000

Dev environment check FAILED: 6 missing item(s):
  - secret occupancy_db_password
  - secret occupancy_secret_key
  - secret rabbitmq_password
  - secret validator_token
  - image ghcr.io/example/metro/occupancy-service:0000000
  - image ghcr.io/example/metro/web:0000000
```

## Networks

| Network (Swarm name) | Kind | Members |
|---|---|---|
| `default` (`metro_default`) | overlay | Every application service and worker, RabbitMQ and web: HTTP and AMQP between services |
| `core-data` (`metro_core-data`) | overlay, `internal: true` | `core-db`, `core-backend`, `core-relay` |
| `ticketing-data` (`metro_ticketing-data`) | overlay, internal | `ticketing-db`, `ticketing-service`, `ticketing-relay`, `ticketing-reconciler`, the ticketing migrate job |
| `notification-data` (`metro_notification-data`) | overlay, internal | `notification-db`, `notification-service`, `notification-consumer` |
| `occupancy-data` (`metro_occupancy-data`) | overlay, internal | `occupancy-db`, `occupancy-service`, `occupancy-consumer` |

- A database is reachable only from its own service and that service's workers. It has no route to the internet
  (`internal`).
- web's nginx proxies to the fixed names `core-api`, `ticketing-api` and `notification-api` (`apps/web/nginx.conf`).
  In dev these are network aliases of `core-backend`, `ticketing-service` and `notification-service` on `default`.
- Published ports:
  - 8000 ticketing-service, 8001 core-backend, 8002 notification-service, 8003 occupancy-service, 8080 web;
  - RabbitMQ publishes no port, so AMQP 5672, management 15672 and Prometheus 15692 are internal only;
  - payment-sim publishes no port.

## Replicas (NFR-044)

- The four APIs and web take their replica count from `API_REPLICAS` (default 1; deploy-dev does not set it). Every
  other service runs one replica: workers, databases, RabbitMQ and payment-sim (SQLite).
- Example: `API_REPLICAS=2 REPO=... TAG=... docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro`.
- The post-deploy check probes `/health/ready` in every replica.
- Before using more than one replica, read the limitations in
  [docs/testing/nfr-044-horizontal-scaling.md](../testing/nfr-044-horizontal-scaling.md) (concurrent first migrations,
  per-replica metrics).

## Start dependencies in Swarm

Swarm ignores `depends_on`. Start order is handled by retries and health instead. Every service uses
`restart_policy: condition: any` (NFR-099, NFR-027): a task that exits for any reason, including a clean stop by a
host reboot or Docker daemon restart, is replaced. With `on-failure`, a reboot left every task "Complete" and the
stack stayed at 0/1 until each service was force-updated by hand.
- **Databases and RabbitMQ:** each has a healthcheck (`pg_isready`, `rabbitmq-diagnostics -q ping`) and
  `restart_policy: any`.
- **APIs:**
  - They connect with a bounded timeout and are restarted when they exit.
  - Docker `HEALTHCHECK` (from the image) probes `/health/live`.
  - `/health/ready` reports the database, and the post-deploy check waits for it.
  - Updates use `start-first` with `failure_action: rollback`, except payment-sim (`stop-first`, because of SQLite).
- **Workers** (relays, consumers, reconciler):
  - They exit non-zero when the broker or database is unavailable, and are restarted (`any`) with a 5 s
    delay (NFR-012).
  - The image `HEALTHCHECK` probes HTTP port 8000, which workers do not serve, so it is disabled for them
    (`healthcheck: disable: true`). Otherwise Swarm would keep replacing them as unhealthy.
- **Migrations:**
  - ticketing-service uses the separate job (step 4 above).
  - core-backend, notification-service, occupancy-service and payment-sim run `python manage.py migrate --noinput`
    before gunicorn in their service command.
  - The workers never migrate.

## Services

Shared variables:
- **Broker** (every AMQP client, MET-116): `RABBITMQ_HOST=rabbitmq`, `RABBITMQ_PORT=5672`, `RABBITMQ_USER=metro`,
  `RABBITMQ_PASSWORD_FILE=/run/secrets/rabbitmq_password`.
- **`JWT_ISSUER=metro-dev`**, set the same for core (issuer) and for ticketing, notification and occupancy
  (verifiers).
- Every app has `SECRET_KEY_FILE`, `ALLOWED_HOSTS` and `JWT_PUBLIC_KEY_FILE`.
- Every app with a database has `POSTGRES_HOST`, `POSTGRES_PORT=5432`, `POSTGRES_DB`, `POSTGRES_USER` and
  `POSTGRES_PASSWORD_FILE`.

| Service | Image | Config (names; values in `dev.yml`) | Secrets (names) | Volumes | Networks | Start / migration |
|---|---|---|---|---|---|---|
| core-db | `postgres:17` | `POSTGRES_DB=core`, `POSTGRES_USER=core`, `POSTGRES_PASSWORD_FILE` | `core_db_password` | `core-db-data` | core-data | `pg_isready` |
| ticketing-db | `postgres:17` | same pattern (`ticketing`) | `ticketing_db_password` | `ticketing-db-data` | ticketing-data | `pg_isready` |
| notification-db | `postgres:17` | same pattern (`notification`) | `notification_db_password` | `notification-db-data` | notification-data | `pg_isready` |
| occupancy-db (new) | `postgres:17` | same pattern (`occupancy`) | `occupancy_db_password` | `occupancy-db-data` | occupancy-data | `pg_isready` |
| rabbitmq (new) | `rabbitmq:4.3-management` (as the local MET-83 stack); `hostname: rabbitmq` | `RABBITMQ_DEFAULT_USER=metro`, `RABBITMQ_DEFAULT_VHOST=/`. The password is read from the secret by the entrypoint. | `rabbitmq_password` | `rabbitmq-data` | default | `rabbitmq-diagnostics -q ping`, start period 30 s |
| payment-sim | `ghcr.io/<repo>/payment-sim:<sha>` | `SECRET_KEY_FILE`, `SERVICE_TOKEN_FILE`, `SIM_DB_PATH=/data/payment_sim.sqlite3`, `ALLOWED_HOSTS` | `payment_sim_secret_key`, `payment_sim_service_token` | `payment-sim-data` | default | **migrate in command (new)**; `stop-first` |
| core-backend | `ghcr.io/<repo>/core-backend:<sha>` | DB, `JWT_PRIVATE_KEY_FILE`, `JWT_PUBLIC_KEY_FILE`, `JWT_ISSUER` | `core_secret_key`, `core_db_password`, `core_jwt_private_key`, `core_jwt_public_key` | none | default (alias `core-api`), core-data | migrate in command |
| core-relay (new) | core-backend image, `python manage.py publish_outbox` | core variables + broker | core secrets + `rabbitmq_password` | none | default, core-data | restart on failure |
| ticketing-service | `ghcr.io/<repo>/ticketing-service:<sha>` | DB, `JWT_*`, `PAYMENT_SIM_URL=http://payment-sim:8000`, `PAYMENT_SIM_TOKEN_FILE`, **`VALIDATOR_TOKEN_FILE` (new)** | `ticketing_secret_key`, `ticketing_db_password`, `core_jwt_public_key`, `payment_sim_service_token`, **`validator_token`** | none | default (alias `ticketing-api`), ticketing-data | migrate job (step 4) |
| ticketing-relay (new) | ticketing image, `python manage.py publish_outbox` | ticketing variables + broker | ticketing secrets + `rabbitmq_password` | none | default, ticketing-data | restart on failure |
| ticketing-reconciler (new) | ticketing image, `python manage.py reconcile_purchases` | ticketing variables (`PURCHASE_RECONCILE_*` defaults) | ticketing secrets | none | default, ticketing-data | restart on failure |
| notification-service | `ghcr.io/<repo>/notification-service:<sha>` | DB, `JWT_*` | `notification_secret_key`, `notification_db_password`, `core_jwt_public_key` | none | default (alias `notification-api`), notification-data | **migrate in command (new)** |
| notification-consumer (new) | notification image, `python manage.py consume_events` | notification variables + broker | notification secrets + `rabbitmq_password` | none | default, notification-data | restart on failure |
| occupancy-service (new) | `ghcr.io/<repo>/occupancy-service:<sha>` | DB, `JWT_*`, `CORE_BACKEND_URL=http://core-backend:8000` | `occupancy_secret_key`, `occupancy_db_password`, `core_jwt_public_key` | none | default, occupancy-data | **migrate in command** |
| occupancy-consumer (new) | occupancy image, `python manage.py consume_occupancy_events` | occupancy variables + broker | occupancy secrets + `rabbitmq_password` | none | default, occupancy-data | restart on failure |
| web (new) | `ghcr.io/<repo>/web:<sha>` (nginx, target `runner`); publishes 8080 (308 to HTTPS except `/health/*`) and 8443 (TLS, NFR-052) | `WEB_TLS=required`, `WEB_HTTPS_PUBLIC_PORT=8443` | `web_tls_cert`, `web_tls_key` (NFR-052, [nfr-052-tls.md](../testing/nfr-052-tls.md)) | none | default | `HEALTHCHECK` `/health/live`; readiness `/health/ready` |

Defaults not set in `dev.yml` come from each service's `config/env.py`, for example the RabbitMQ timeouts
(NFR-012), `JWT_ACCESS_TTL_SECONDS` and `PURCHASE_RECONCILE_*`.

## One-time setup on the dev VM (human with VM access)

The ten existing secrets were created when the stack was first set up. Create the **four new secrets** once, before
the first deploy of this version. Each command generates a value and sends it straight to Swarm; nothing is echoed.

```bash
printf '%s' "$(openssl rand -base64 32)" | docker secret create rabbitmq_password -
printf '%s' "$(openssl rand -base64 48)" | docker secret create occupancy_secret_key -
printf '%s' "$(openssl rand -base64 32)" | docker secret create occupancy_db_password -
# The validator token must also be given to the validator devices / validator-sim, so keep a copy in the team's
# password manager; Swarm secrets cannot be read back.
validator_token_value="$(openssl rand -hex 32)"
printf '%s' "$validator_token_value" | docker secret create validator_token -
# store "$validator_token_value" in the password manager now, then:
unset validator_token_value
```

Then check them by name only:

```bash
docker secret ls --format '{{.Name}}'
REPO=<owner/repo, lowercase> TAG=<sha> bash scripts/deploy/check-dev-environment.sh pre
```

Notes:
- **The RabbitMQ user and password are applied on first boot only** (empty `rabbitmq-data` volume). To rotate later:
  1. create the new secret (`rabbitmq_password_v2`);
  2. change the user's password with
     `docker exec <rabbitmq container> sh -c 'rabbitmqctl change_password metro "$(cat /run/secrets/<new secret>)"'`,
     after mounting the new secret;
  3. switch the services to it.
- **`JWT_ISSUER=metro-dev` is now set explicitly.** Before this, core issued tokens with no issuer, while
  notification-service verifies against its built-in default `test-core-backend` (`config/settings.py`). The
  change ends existing dev sessions once; users log in again.

## Rollback

- **Whole stack to the last known good** (the last commit whose smoke check passed, NFR-073):
  `bash scripts/deploy/rollback.sh rollback`, with its image check and recheck. See
  [smoke-checks-and-rollback.md](smoke-checks-and-rollback.md).
- **Per service:** a failed update rolls back on its own (`failure_action: rollback`). By hand:
  `docker service rollback metro_<service>`.
- **Whole stack:** check out the previous commit and run
  `REPO=<repo> TAG=<previous sha> docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro`.
- **New services** stay unless removed: `docker service rm metro_<service>`.
- **Data:** volumes survive both. Migrations are not reversed: they follow expand/contract, so the previous image
  still works with the newer schema.
- **Ticketing migrations after a whole-stack rollback:** rolling back to a commit before MET-147 also restores the
  older deploy-dev job, which migrates on `metro_default`. That is where `ticketing-db` lives again in the older
  stack file.

## Decisions and open items

- **RabbitMQ vhost: decided, `/` for now (MET-147, user decision).** occupancy-service has no `RABBITMQ_VHOST`
  setting, so a dedicated vhost would cut it off from `TicketValidated` and `Trip*` events. All clients share `/` with
  the dedicated non-guest user `metro`. Move to a dedicated vhost once occupancy-service reads `RABBITMQ_VHOST`.
- **RabbitMQ user tag: open.** The default user `metro` has the `administrator` tag. A separate least-privilege
  application user is a hardening follow-up.
- **Email (SMTP) in dev: not defined.** notification-service defaults to `EMAIL_HOST=localhost:1025`, and no SMTP
  service exists in dev, so email-channel deliveries fail and are retried with recorded attempts. Team decision: add
  a dev mail sink (for example Mailpit) or keep in-app only.
- **Occupancy → core service token: not defined.** occupancy-service can send `CORE_SERVICE_TOKEN_FILE`, but
  core-backend has no setting that checks such a token. It is left unset.
- **Not managed here:** `validator-sim` and `disruption-sim` are command-line tools run on demand (NFR-003). Docker
  on the VM and the runner registration are not managed here either. The runner's environment check and its one-time
  node label are in [environments.md](environments.md).
