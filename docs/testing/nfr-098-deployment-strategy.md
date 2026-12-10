# NFR-098: deployment strategy, demonstrated

NFR-098 (Must): "A deployment strategy (rolling, blue-green, canary…) shall be selected, justified and implemented."

- **Ticket:** MET-146, 2026-12-10, base `54bf5d3`.
- **Decision:** [docs/decisions/nfr-098-deployment-strategy.md](../decisions/nfr-098-deployment-strategy.md), a
  health-gated Swarm rolling update with automatic rollback. APIs and web are start-first; workers and payment-sim are
  stop-first.
- **Policy:** [deploy/stack/dev.yml](../../deploy/stack/dev.yml).
- **Demonstration:** [tests/system/run_rolling_update.py](../../tests/system/run_rolling_update.py). Evidence:
  [nfr-098-deployment-strategy/rolling-update.json](nfr-098-deployment-strategy/rolling-update.json), with the
  timeline, every probe request summarised per phase, task histories, `UpdateStatus` and each command.

## Setup

**The host:** a throw-away `docker:dind` container (Docker 29), single-node Swarm, removed at the end
(`dind_removed: true`). It is the MET-145 exercise approach: `setup-dev-host.sh` generates dummy secrets, then the
`deploy-dev` steps from `ci.yml` run against `deploy/stack/dev.yml` with this change's policy. **Not the dev VM.**

**The versions.** No service code changes between them:
- **A:** every image built from this checkout, with `org.opencontainers.image.version=A`.
- **B:** the same build with the label `version=B`. It is a different image, so Swarm rolls the service.
- **C:** B plus `ENV DJANGO_SETTINGS_MODULE=config.nfr098_broken`. A configuration error: the container exits at
  start.

**The probe** runs inside dind. Every 150 ms it calls, through the published ports:
- ticketing `/health/ready`;
- ticketing `GET /api/ticketing/v1/ticket-types` (a real database read);
- core `/health/ready`.

Its timestamps come from the same clock as the phase markers.

## Results

**Final run (2026-12-10 13:16–13:25 UTC): 9 of 9 checks passed. 6,408 probe requests in total.**

### Policy applied, read back from Swarm (ticketing-service)

| Setting | Value |
|---|---|
| `UpdateConfig` | parallelism 1, delay 10 s, order **start-first**, failure_action **rollback**, monitor **60 s**, max_failure_ratio 0 |
| `RollbackConfig` | parallelism 1, order **start-first**, failure_action **pause**, monitor 60 s, max_failure_ratio 0 |

### Phases

| Phase | What was done | Swarm | Probe requests (failed) | Latency p50 / p95 / max |
|---|---|---|---|---|
| (a) deploy A | `docker stack deploy` (TAG=A), ticketing migration job, post-deploy check | all services 1/1, ready; both rolled services on A | baseline: 90 (0) | 7.7 / 11.1 / 15.6 ms |
| (b) ticketing A → B | `docker service update --image …:B` | new task running 13:17:55.9; old task shut down 13:17:59.8: **3.9 s overlap** (start-first); 67 s including the 60 s monitor | 1,152 (**0**) | 7.3 / 10.3 / 433.8 ms |
| (b) core A → B | same | new running 13:19:04.3; old shut down 13:19:08.2: **3.9 s overlap**; 67 s | 1,152 (**0**) | 7.4 / 10.4 / 383.2 ms |
| (c) ticketing B → C (broken) | `docker service update --image …:C` | 2 C tasks exited with "non-zero exit (1)" (13:20:12, 13:20:19). `UpdateStatus` = **`rollback_completed`** (started 13:20:09.6, completed 13:21:22.3: **73 s**, of which 60 s is the rollback monitor). The B task kept running throughout. | 1,263 (**0**) | 7.4 / 10.4 / 13.1 ms |
| (d) manual rollback of core B → A | `docker service rollback metro_core-backend` | A running 13:21:34.0, B shut down 13:21:37.9: the **rollback was start-first** too (the new `rollback_config`); `rollback_completed` after 66 s | 1,152 (**0**) | 7.3 / 10.4 / 366.8 ms |
| (e) ticketing with an unreachable database host | `docker service update --env-add POSTGRES_HOST=nfr098-no-such-db` | the new task is live-healthy (`/health/live` 200), so the gate passed it; **no automatic rollback** (`UpdateStatus` `updating`, then done) | 152 (**26**: 13 × 503 ready, 13 × 500 ticket-types, over 57 s) | 7.3 / 10.5 / 12.4 ms (successful requests) |
| (e) manual rollback | `docker service rollback metro_ticketing-service` | `rollback_completed` after 67.6 s | 994 (**4**, in the first 4.7 s, until the old spec's task served again) | 7.4 / 10.4 / 474.3 ms |

The maximum latencies of 366–474 ms fall in the seconds around each switch of tasks; p95 stayed at about 10 ms.

`UpdateStatus` read right after `docker service update --detach=false` returned showed `updating` for (b) and (e).
The command returns when the service converges; Swarm keeps the state until its monitor window has passed.

### What it shows

1. **Rolling update with no failed request.**
   - Ticketing and core updated one after the other with 0 of 2,304 requests failing, including a real database read.
   - New and old tasks overlapped for about 4 s each (start-first).
   - Final tasks: B.
2. **A broken version is caught and rolled back automatically.**
   - C never became healthy: its tasks exited at start.
   - Swarm rolled back within its monitor, and the service answered from B the whole time (0 of 1,263 failed).
3. **Manual rollback works and does not drop the service:** `docker service rollback` returned core to A with
   0 failed requests, using the start-first `rollback_config`.
4. **Limit of the strategy, recorded on purpose.**
   - A version that starts but cannot reach its database passes the liveness-based gate.
   - Requests failed (26 in 57 s) until a manual rollback.
   - This is the trade-off in the decision record: Swarm health stays on `/health/live`, so a database outage does not
     make Swarm restart every API. Readiness is caught by the post-deploy check, and recovery is
     `docker service rollback`.

### Other observations from the runs

- **The migration job can fail in dind.** On runs 2 and 3, the `deploy-dev` migration job
  (`run-ticketing-migrations.sh`) failed: once because my demo did not pass the step's `MIGRATE_ALLOWED_HOSTS`, then
  with "failed to resolve host 'ticketing-db'" from its one-off Swarm task. On the final run it succeeded
  (`migration_job_exit: 0`). The demo has a recorded fallback (migrate inside the running ticketing task), which this
  run did not need. Why name resolution failed once is **not determined**.
- **The post-deploy check accepted a worker at 0/1.** On run 3, `check-dev-environment.sh post` printed
  `ok metro_ticketing-relay 0/1` and `ok metro_ticketing-reconciler 0/1`, so it accepts a worker with no running task.
  Out of scope here; worth a check in a separate ticket.
- **core started before its database.** On first deploy, core-backend's first task exited with code 1 (13:17:22)
  before its database was ready and was replaced, as `restart_policy` intends ([dev.yml](../../deploy/stack/dev.yml),
  "Start order").

## Attempts

1. **Run 1:** `setup-dev-host.sh` failed: `set: pipefail\r`. This Windows checkout has CRLF line endings. The demo now
   copies `scripts/`, `deploy/` and `.github/` into the dind container with LF line endings.
2. **Run 2:** completed. `ticket-types` returned 500 from the baseline on, because the migration job had failed (the
   missing `MIGRATE_ALLOWED_HOSTS`, my demo's bug). The readiness probes had 0 failures in (b)–(d).
3. **Run 3:** the migration job failed with the name-resolution error above. Same 500s.
4. **Run 4 (evidence):** 9/9.

## Limitations

- **The evidence is from an uncommitted tree, not from a PR commit, and was not re-run on the PR head.**
  - `rolling-update.json` records `revision` `54bf5d3` (the base) with `git_dirty: true`. The run used this change
    before it was committed as `7ca3f12`. There is no record of which uncommitted edits were present.
  - What can be checked: the `UpdateConfig` and `RollbackConfig` that Swarm read back during the run (parallelism 1,
    delay 10 s, `start-first`, `rollback`, monitor 60 s, max_failure_ratio 0; rollback `start-first`, `pause`,
    monitor 60 s) match `x-app-deploy` in `deploy/stack/dev.yml` at the PR head. The review follow-up only added
    comments to `dev.yml` and merged `main`, which did not change `dev.yml` or the demo script.
  - Not re-run after the review (PR #135). A re-run on a committed head would give `git_dirty: false`.
- **Single node, dind, not the VM.** A rolling update protects against a bad version, not against the loss of the host.
- **Migrations not exercised as part of the update.** A and B have the same schema, so expand/contract across a
  rolling update was not demonstrated.
  - Ticketing migrates in a pipeline job before the update.
  - core, notification, occupancy and payment-sim migrate at task start (see the decision record, constraint 1).
- **Only ticketing and core were rolled.**
  - Workers, payment-sim (stop-first) and web follow the same mechanism but were not exercised.
  - payment-sim's stop-first update means a short window in which purchases go `PENDING` and are reconciled later.
- **One replica per API.** With `API_REPLICAS` > 1, `parallelism: 1` and `delay: 10s` apply between replicas; not
  run.
- **Readiness is not part of the Swarm gate** (phase (e)). The failing post-deploy check and a manual rollback are
  the recovery.
- **Production promotion currently fails** (owned by MET-141). It deploys the same `dev.yml`, so the same policy will
  apply once it runs.
- **Which version answered is not recorded per request.** `/health/version` (MET-142) was not used, as instructed.
  The task timelines and `UpdateStatus` show which task was running.
