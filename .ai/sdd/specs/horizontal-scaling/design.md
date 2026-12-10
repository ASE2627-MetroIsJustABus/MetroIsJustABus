# Design — Horizontal scaling of stateless components (NFR-044)

**Status:** DRAFT for team review (MET-112). Requirements: [requirements.md](requirements.md).

## 1. Which roles are stateless (HS-01)

| Role (dev.yml service) | Stateless? | Where its authoritative state lives | Several instances |
|---|---|---|---|
| core-backend API | Yes | `core-db`: users, sessions (`session_id` in the JWT is checked against the database), network, schedules, disruptions, outbox | Allowed (`API_REPLICAS`) |
| ticketing-service API | Yes | `ticketing-db`: purchases (unique idempotency key), tickets (row lock on validation), validation attempts, outbox | Allowed |
| notification-service API | Yes | `notification-db`: inbox, subscriptions, preferences | Allowed |
| occupancy-service API | Yes | `occupancy-db` | Allowed; readiness only, no correctness scenario run (limitation) |
| web (nginx, static assets + `/api/*` proxy) | Yes | None (files in the image) | Allowed |
| core-relay, ticketing-relay | Worker | Outbox rows in the service database | **One.** `select_for_update(skip_locked=True)` is designed for several relays (tech-stack.md) but is not verified here |
| notification-consumer, occupancy-consumer | Worker | Inbox tables | **One.** Not verified with competing consumers |
| ticketing-reconciler | Worker | Purchases | **One.** Not verified |
| core-db, ticketing-db, notification-db, occupancy-db, rabbitmq | Stateful | Volumes | One (by design) |
| payment-sim | Stateful | SQLite file on a volume; `stop-first` so two tasks never open it | One |

What the code review of the HTTP roles found (HS-02), at the base commit of this work:
- No `CACHES`, `SESSION_ENGINE` or DRF throttle classes are configured; DRF's `Throttled` appears only in the error
  mapping. Authentication is a JWT verified with the public key; core's session state is a database row.
- No module-level mutable state, `lru_cache` or local files are used for business data.
- Per-instance data that is **not authoritative**: Prometheus metrics (each instance counts its own requests; gunicorn
  multiprocess files in the container) and logs. They are observations, not answers to clients.
- Idempotency and double-spend protection are in the database, not in a process: unique idempotency key on
  purchases, `select_for_update()` on the ticket row during validation (principles 1, 2).

## 2. Deployment configuration (HS-03, HS-04)

- `deploy/stack/dev.yml`: the shared `x-app-deploy` block (four APIs and web) uses `replicas: ${API_REPLICAS:-1}`.
  `docker stack deploy` substitutes the variable; unset means one replica, so the deploy-dev job is unchanged.
  Scaling a running stack: `API_REPLICAS=2 docker stack deploy ...` (persists across deploys only while the variable
  is set) or `docker service scale metro_<service>=2` (reset to the file's value by the next `stack deploy`).
- Routing: Swarm gives each service a virtual IP; the ingress routing mesh balances published ports and the VIP
  balances service-to-service calls. web's nginx re-resolves `core-api`, `ticketing-api` and `notification-api`
  every 10 s (`apps/web/nginx.conf`), so a new or removed instance is used without an nginx reload.
- Rolling updates keep the existing `update_config` (`order: start-first`, `failure_action: rollback`); Swarm's
  default `parallelism: 1` updates one task at a time.
- `scripts/deploy/check-dev-environment.sh post` probes `/health/ready` inside every running container of each HTTP
  service and reports `failed (k of n instances)` (HS-04).

## 3. Start-up migrations with several instances (HS-06)

core-backend, notification-service and occupancy-service run `migrate --noinput` before gunicorn in their dev.yml
command; ticketing-service uses a separate migration job. With several replicas:
- scaling up a running service: the new task finds every migration applied; `migrate` is a no-op;
- rolling update: tasks are replaced one at a time, so two `migrate` runs do not overlap within one service;
- creating a service with `API_REPLICAS>1` on an empty database (first deploy) or a deploy that brings a new
  migration while several tasks start at once: two `migrate` runs can overlap. Django does not lock the migration
  table. PostgreSQL runs each migration in a transaction, so a losing run fails and rolls back, the task exits
  non-zero and `restart_policy: on-failure` restarts it. The demonstration measures this (step 7); the outcome is in
  [review.md](review.md).

## 4. Demonstration (HS-05, HS-06)

`tests/system/run_horizontal_scaling.py`, on the disposable MET-83 Compose stack (never the shared dev stack):
1. scale core-api, ticketing-api and notification-api to two instances with
   `docker compose up -d --no-deps --no-recreate --scale <api>=2`;
2. route 60 requests per API through a router container that runs the committed `apps/web/nginx.conf` in the web
   runner's pinned nginx base image; each request carries a unique marker and must appear in exactly one instance's
   gunicorn access log, and every instance must serve some;
3. log in on core instance 1, use the token on every instance; log out on instance 1, check instance 2 rejects it;
4. send one purchase idempotency key to both ticketing instances at once, then replay it through the router;
5. validate a one-journey ticket concurrently on both ticketing instances (validator device authenticated in-process,
   because agents may not read the device token file; the view, service and transaction code of each instance run);
6. stop one ticketing instance while requests flow through the router; read the purchase back from the survivor;
7. run `migrate` concurrently from both core instances against a new, empty database.

The Compose stack, not Swarm, is used because it is the repository's disposable system-test environment. Compose
balances by DNS round robin (nginx receives every instance's address); Swarm balances by service VIP. The application
behaviour under test (no instance-local state) is the same; the Swarm routing mesh itself is not exercised here.
