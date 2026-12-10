# Decision Record: Deployment Strategy (`NFR-098`)

- **Date:** 2026-12-10
- **Related Linear Issue:** `MET-146` (`NFR-098`: "A deployment strategy (rolling, blue-green, canary…) shall be
  selected, justified and implemented.")
- **Scope:** the dev Swarm stack ([deploy/stack/dev.yml](../../deploy/stack/dev.yml)) and production, which deploys
  the same file plus [prod.override.yml](../../deploy/stack/prod.override.yml)
  ([production-promotion.md](../deploy/production-promotion.md)). The override sets environment only, so the rollout
  policy is the same in both.
- **Sources (linked, not repeated):**
  - [dev-environment.md](../deploy/dev-environment.md), "Start order", "Rollback";
  - [conventions.md](../../.ai/steering/conventions.md), "Database";
  - [health-metrics design](../../.ai/sdd/specs/health-metrics/design.md);
  - [ci.yml](../../.github/workflows/ci.yml) `deploy-dev`;
  - the outbox publishers, the purchase reconciler and the consumers (cited below).
- **Verification:** [nfr-098-deployment-strategy.md](../testing/nfr-098-deployment-strategy.md), a demonstration on
  a throw-away docker:dind Swarm with
  [tests/system/run_rolling_update.py](../../tests/system/run_rolling_update.py).

Rule for this record: a reason is quoted or paraphrased from a source above or from the code. Where the repository
gives no reason, this record says **not recorded**.

## 1. Decision

**Docker Swarm rolling update, health-gated, with automatic rollback.** Per service:

| Role | Order | Gate | On failure | Rollback order |
|---|---|---|---|---|
| HTTP APIs (core-backend, ticketing, notification, occupancy) and web | `start-first`: the new task must be healthy before the old one stops | container healthcheck (image `HEALTHCHECK`, `/health/live`) during `monitor: 60s` | `failure_action: rollback` | `start-first` |
| Workers (relays, reconciler, consumers) | `stop-first` | the process staying up during `monitor: 30s` (no HTTP, healthcheck disabled) | `rollback` | `stop-first` |
| payment-sim | `stop-first`: the SQLite file must never be opened by two tasks at once ([dev.yml](../../deploy/stack/dev.yml) comment) | healthcheck, `monitor: 60s` | `rollback` | `stop-first` |
| Databases, RabbitMQ | Swarm defaults; RabbitMQ `stop-first` ("one broker node owns the data volume") | `pg_isready` / `rabbitmq-diagnostics` | not configured | — |

All rolling roles use `parallelism: 1` and `max_failure_ratio: 0`. A rollback that fails itself
(`rollback_config.failure_action: pause`) stops for a human instead of looping.

### Values made explicit by MET-146 (`deploy/stack/dev.yml`)

| Setting | Before | Now | Why |
|---|---|---|---|
| `update_config.monitor` (APIs, web, payment-sim) | 30s | **60s** | The image `HEALTHCHECK` (start-period 5 s, interval 15 s, 3 retries) can declare a task unhealthy up to about 50 s after it starts; a 30 s watch could end before that |
| `rollback_config` (all rolling roles) | not set (Swarm default: **stop-first**, parallelism 1, failure_action pause) | **start-first** for APIs and web, stop-first for workers and payment-sim; monitor as for updates | A rollback with the default stop-first would drop an API for the length of a restart, exactly when it is recovering from a bad update |
| `parallelism`, `delay`, `max_failure_ratio` | Swarm defaults (1, 0 s, 0) | 1, **10 s** (APIs and web), 0 | written out so the policy is complete in one place; the delay lets each replica settle before the next is replaced when `API_REPLICAS` > 1 |

## 2. Alternatives

| Strategy | Why not chosen |
|---|---|
| **Blue-green** (two full stacks, switch traffic) | One node, and each service owns one stateful database volume, so a second colour would need either shared databases (then the cut-over is no longer atomic) or a data copy. The ports are published by Swarm's ingress for one service each, so a switch needs a router in front, which the stack does not have. Not recorded as discussed by the team; this is the technical constraint visible in `dev.yml`. |
| **Canary** (a fraction of traffic to the new version) | Needs several replicas and weighted routing. Swarm's VIP balances evenly, and dev runs one replica per API (`API_REPLICAS` unset). With `API_REPLICAS=2`, `parallelism: 1` with `start-first` briefly gives a 1-of-N exposure, but that is not a controlled canary with metrics-based promotion. |
| **Recreate** (stop all, then start) | A visible outage on every deploy. The HTTP roles are stateless ([dev.yml](../../deploy/stack/dev.yml) header, NFR-044), so nothing requires it for them. It is used only where two instances must not coexist (payment-sim's SQLite, RabbitMQ's volume), as `stop-first`. |
| **Rolling, start-first** (chosen) | Built into Swarm, which the project already uses ([tech-stack.md](../../.ai/steering/tech-stack.md)). No extra router. Zero-gap for stateless HTTP roles. Automatic, per-service rollback. |

## 3. Constraints the strategy relies on (checked in the code)

1. **Old and new versions run side by side for a short time, so schema changes must be backward compatible.**
   - Conventions: "Schema changes follow expand/contract. Migrations run as a pipeline step before deployment, never
     at application start-up" ([conventions.md](../../.ai/steering/conventions.md), Database).
   - **What the stack actually does differs per service.**
     - ticketing-service migrates in a one-off Swarm job before `docker stack deploy` (`deploy-dev`, "Run
       ticketing-service migrations").
     - core-backend, notification-service, occupancy-service and payment-sim run `python manage.py migrate --noinput`
       in the task command, at start-up ([dev.yml](../../deploy/stack/dev.yml)).
   - **Consequence:** with `start-first`, the new task migrates while the old task still serves, so expand/contract is
     mandatory there.
   - **Decision (limit on start-first, PR #135 review):** the start-up migrations are a known deviation from
     conventions.md, recorded here and next to each command in [dev.yml](../../deploy/stack/dev.yml). Until a
     follow-up moves them to pipeline jobs like ticketing's, start-first for core-backend, notification-service and
     occupancy-service holds only under these rules:
     - A release of one of these services ships only **expand** migrations: additive, and backward compatible with
       the image that is still serving (new nullable or defaulted columns, new tables, new indexes).
     - A **contract** step (drop or rename a column or table, tighten a constraint, change a type) goes in a later
       release, after every running task uses the new schema. A release that cannot follow this must not use the
       rolling update: an operator deploys it stop-first by hand, with the outage that implies.
     - A failed start-up migration makes the new task exit. Swarm rolls back to the old image, which keeps working
       only because the migration was expand-only. Migrations are not reversed (section 4).
     - payment-sim also migrates at start, but it is stop-first, so no old task runs alongside the new one.
   - This record does not change the commands. Moving those migrations to pipeline jobs is follow-up MET-197, not decided
     here.
2. **Workers are stop-first, but the code does not strictly require it.**
   - Both relays claim rows with `select_for_update(skip_locked=True)`
     ([ticketing](../../apps/ticketing-service/outbox/publisher.py), [core](../../apps/core-backend/outbox/publisher.py)).
   - The purchase reconciler does the same ([purchases/services.py](../../apps/ticketing-service/purchases/services.py)).
   - Both consumers deduplicate through `inbox_event` and use a prefetch of 10.
   - So two instances of a worker would not double-publish or double-apply.
   - `stop-first` was the existing setting, with the comment "one worker of each role at a time"; the reason for
     preferring it over `start-first` is **not recorded**.
   - Its cost is a short pause in publishing and consuming. The outbox and the durable queues buffer it (NFR-021).
3. **payment-sim is stop-first.** During its update, purchases that reach it time out. ticketing answers `202
   PENDING`, and the reconciler completes them later (FR-033, NFR-015).
4. **Health means "the process is alive", not "its database answers".** The image `HEALTHCHECK` probes
   `/health/live`. Readiness (`/health/ready`, database) is checked after the deploy by
   `scripts/deploy/check-dev-environment.sh post`.
   - Why: a Swarm healthcheck that fails gets the container killed and restarted, and the health-metrics design keeps
     "dependency unavailable" (live 200, ready 503) apart from "instance broken". So a database outage must not make
     Swarm restart every API.
   - **Trade-off, demonstrated in phase (e) of the demo:** a new version that starts but cannot reach its database
     passes the rollout gate. The post-deploy check then fails the pipeline, and recovery is a manual rollback.
5. **Single node.** Both stacks are single-node Swarms ([environments.md](../deploy/environments.md)). A rolling
   update protects against a bad version, not against the loss of the host.

## 4. Recovery behaviour

| Situation | What happens | Who acts |
|---|---|---|
| The new task does not become healthy, or exits, within `monitor` | Swarm stops the update and rolls the service back to the previous spec (start-first for APIs), automatically | nobody |
| The rollback itself fails | `rollback_config.failure_action: pause`: the service stays paused for inspection | operator |
| Update succeeded but the version is wrong (for example readiness fails, phase (e)) | `docker service rollback metro_<service>` returns to the previous spec, using `rollback_config` | operator; the failing post-deploy check alerts |
| Whole stack to an earlier commit | `REPO=<repo> TAG=<previous sha> docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro` from a checkout of that commit ([dev-environment.md](../deploy/dev-environment.md), "Rollback") | operator |
| Data | Volumes survive every rollback. Migrations are not reversed: expand/contract keeps the previous image working on the newer schema | — |

Production promotion currently fails at its gate (owned by MET-141). When it deploys, the same policy applies,
because prod uses `dev.yml`.
