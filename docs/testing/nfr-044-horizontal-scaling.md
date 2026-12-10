# NFR-044: horizontal scaling of stateless components

NFR-044 (Could, source (A)): "Stateless components shall be horizontally scalable."
Linear: [MET-112](https://linear.app/metroisjustabus-ase/issue/MET-112). Spec:
[.ai/sdd/specs/horizontal-scaling/](../../.ai/sdd/specs/horizontal-scaling/) (requirements HS-01 to HS-06, design,
tasks, [review](../../.ai/sdd/specs/horizontal-scaling/review.md)).

No replica, throughput or latency target is approved for NFR-044. Two instances per API are a demonstration value,
not a target, and nothing here is a performance result.

## What is scalable, and how

| Role | Instances | Why |
|---|---|---|
| core-backend, ticketing-service, notification-service, occupancy-service APIs; web | `API_REPLICAS` (default 1) | No authoritative state in the process: JWT authentication, core sessions as database rows, idempotency and ticket locks in PostgreSQL ([design §1](../../.ai/sdd/specs/horizontal-scaling/design.md#1-which-roles-are-stateless-hs-01)) |
| Relays, consumers, reconciler | 1 | Workers; competing instances not verified |
| Databases, RabbitMQ, payment-sim (SQLite) | 1 | Stateful |

Dev Swarm stack ([`deploy/stack/dev.yml`](../../deploy/stack/dev.yml)):

```bash
API_REPLICAS=2 REPO=<owner>/<repo> TAG=<sha> docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro
```

```bash
docker service scale metro_ticketing-service=2
```

The first form persists while `API_REPLICAS` is set on every deploy; the second lasts until the next
`docker stack deploy`, which applies the file's value again (1 when `API_REPLICAS` is unset, as in deploy-dev).
`scripts/deploy/check-dev-environment.sh post` now probes `/health/ready` in every replica.

`docker stack config -c deploy/stack/dev.yml` (Docker 29.9.3, 2026-12-09) renders `replicas: 1` for every service with
`API_REPLICAS` unset, and `replicas: 2` for exactly core-backend, ticketing-service, notification-service,
occupancy-service and web with `API_REPLICAS=2`.

## Demonstration (2026-12-09)

Runner: [`tests/system/run_horizontal_scaling.py`](../../tests/system/run_horizontal_scaling.py) on the disposable
MET-83 Compose stack. Result: [`nfr-044-horizontal-scaling/results.json`](nfr-044-horizontal-scaling/results.json),
`"result": "passed"`, run from 18:16:32 to 18:18:04 UTC.

```bash
uv run tests/system/run_horizontal_scaling.py --out docs/testing/nfr-044-horizontal-scaling
```

| Step | What was done | Observed |
|---|---|---|
| 1 Scale-out | `docker compose up -d --no-deps --no-recreate --scale core-api=2 --scale ticketing-api=2 --scale notification-api=2 ...` | Two distinct containers per API, same image; the first instance kept its container; every instance `/health/ready` 200 after 7.7 s |
| 2 Routing | 60 GETs per API through the router (`apps/web/nginx.conf`, never restarted), each with a unique marker | All 360 answered 200. Every marker is in exactly one instance's access log. Split per API: core 36/24, ticketing 26/34, notification 34/26 |
| 3 Sessions | Login on core instance 1; token used on each instance; second session logged out on instance 1 | Token accepted (200) on both instances of core, ticketing and notification. Instance 2: session 200 before, 401 after the logout on instance 1 |
| 4 Purchase | One `Idempotency-Key` sent to both ticketing instances at the same moment, then replayed through the router | Answers 202 `PENDING` and 201 `COMPLETED` with the same purchase id; replay 201, same id. Database: 1 purchase, 1 ticket. payment-sim: 1 request, 1 charge, `APPROVED` |
| 5 Validation | The one-journey ticket from step 4 validated by both instances at once, 3 attempts each | 1 `ACCEPTED`, 5 `REJECTED` `NO_JOURNEYS_LEFT`; ticket `USED_UP` with 0 journeys left; 6 attempts recorded |
| 6 Instance loss | Ticketing instance 2 stopped 2 s into a 25 s stream of GETs through the router | 18 requests before and 145 after the stop, 0 failed. Purchase from step 4 read back from the survivor: 200 `COMPLETED`. The stopped instance restarted and became ready |
| 7 Start-up migrations | `migrate` started at the same instant from both core instances against a new, empty database | One run exited 1 (`Key (typname, typnamespace)=(scheduled_trips, 2200) already exists`), the other 0. A re-run exited 0; 23 migrations applied, 0 pending |

Step 7 shows the design's expectation ([design §3](../../.ai/sdd/specs/horizontal-scaling/design.md#3-start-up-migrations-with-several-instances-hs-06)):
two first-time migrations on one database collide; the loser's transaction is rolled back and a restart completes
it. In Swarm the losing task exits non-zero and `restart_policy: on-failure` restarts it.

### Run environment and deviations

- Docker Engine 29.9.3 in an ephemeral cloud sandbox, not the dev VM. Branch `claude/sweet-ritchie-djvash` on top of
  `f8cebb5`; the runner and spec files were not yet committed and were not changed after the run.
- The web image was not built: its npm and Playwright stages need registry access that the sandbox's build
  containers did not have. The router runs the committed `apps/web/nginx.conf` in the web runner's pinned base image
  (`nginxinc/nginx-unprivileged:1.31.7-alpine`, same digest and nginx settings), without the static assets.
  `demonstrate()` therefore ran in its fixture mode (Python service images only; no browser purchase).
- The sandbox reaches package registries only through an HTTPS proxy with its own CA. For the image builds only, the
  local `python:3.13-slim-bookworm` image was replaced by a copy that trusts that CA, and the Docker client was set to
  pass the proxy to builds and containers. No repository file was changed for this; it does not change application
  code or configuration.
- Compose balances by DNS round robin (nginx receives every instance's address). Swarm uses a service VIP and the
  ingress routing mesh, which this run did not exercise.

## Limitations

1. **No Swarm run with `API_REPLICAS=2`.** The stack file renders correctly, and
   `scripts/infra/dind_exercise.py --api-replicas 2` can deploy it in a throw-away docker:dind Swarm, but that
   exercise was not run here (same registry restriction). The dev VM was not changed.
2. **Concurrent first migrations collide** (step 7). Harmless with restart-on-failure, but the first deploy with
   `API_REPLICAS>1`, or a new migration while several tasks start at once, shows failed tasks until a restart.
   Moving migrations of core, notification and occupancy to a job, as ticketing does (MET-137), would remove this.
3. **occupancy-service API** is not in the MET-83 stack; its multi-instance behaviour is covered by design review
   only, not by a run.
4. **Validation authentication in step 5** is in-process: agents may not read the validator token file. The HTTP
   token check itself is covered by `apps/ticketing-service/tickets/tests/test_service_auth.py`.
5. **Metrics per instance.** Prometheus counters live in each instance. The local metrics gateway
   (`observability/prometheus/metrics-gateway.conf`) and any scrape through a service name reach one instance per
   scrape, so with several replicas the series mix instances. Per-task scraping (for example Swarm `tasks.<service>`
   DNS discovery) is needed before running several replicas where metrics matter (NFR-071).
6. **Workers stay at one instance**; several relays, consumers or reconcilers are not claimed.
7. `tests/infra/test_horizontal_scaling.py` is not run by any CI job (like the other `tests/infra` guards).
