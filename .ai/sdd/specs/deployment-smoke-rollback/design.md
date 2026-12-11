# MET-128: deployment smoke checks and rollback — design

Requirements: [requirements.md](requirements.md) (SR-01 to SR-07, decisions D-1 to D-5).
Builds on the NFR-098 rollout policy ([decision record](../../../docs/decisions/nfr-098-deployment-strategy.md)):
Swarm already rolls a service back on its own when its new task does not become healthy. What it cannot catch is
a deployment that is healthy by liveness but wrong: a mixed-version stack after one service rolled back, a
readiness failure, an essential endpoint that fails. This design adds the check that catches those, and the way
back to the last version that passed it.

## 1. Smoke check (`scripts/deploy/smoke_check.py`)

Python standard library only (the runners already run `python3` in `deploy-dev`). Every check is one `GET` through
the published ports, so it sees what a user sees. No check writes data (D-1).

| ID | Component | Request | Passes when | Essential function |
|---|---|---|---|---|
| SC-01 | web | `GET /` | 200, `text/html` | the web application is served |
| SC-02 | web | `GET /api/core/v1/lines` | 200, JSON | the web ingress routes API calls to core-backend |
| SC-03 | web | `GET /version.json` | 200, `revision` = expected | web runs the expected build |
| SC-04 | core-backend | `GET /health/ready` | 200 | core database reachable |
| SC-05 | core-backend | `GET /health/version` | 200, `revision` = expected | core runs the expected build |
| SC-06 | core-backend | `GET /api/core/v1/lines` | 200, JSON | network consultation (FR-001) |
| SC-07 | core-backend | `GET /api/core/v1/stops` | 200, JSON | network consultation (FR-001) |
| SC-08 | core-backend | `GET /api/core/v1/auth/jwks` | 200, at least one key | every service can verify passenger and staff tokens |
| SC-09 | ticketing-service | `GET /health/ready` | 200 | ticketing database reachable |
| SC-10 | ticketing-service | `GET /health/version` | 200, `revision` = expected | ticketing runs the expected build |
| SC-11 | ticketing-service | `GET /api/ticketing/v1/ticket-types` | 200, JSON | ticket catalogue read (purchase precondition) |
| SC-12 | notification-service | `GET /health/ready` | 200 | notification database reachable |
| SC-13 | notification-service | `GET /health/version` | 200, `revision` = expected | notification runs the expected build |
| SC-14 | notification-service | `GET /api/notifications/v1/inbox` without a token | 401 with the error shape | the API and its authentication layer answer |
| SC-15 | occupancy-service | `GET /health/ready` | 200 | occupancy database reachable |
| SC-16 | occupancy-service | `GET /health/version` | 200, `revision` = expected | occupancy runs the expected build |
| SC-17 | occupancy-service | `GET /api/occupancy/v1/trips/<nil uuid>/expected-crowding?serviceDate=<today>` | 200, JSON with `expectedCrowding` | public expected crowding (a database read, FR-053) |

- The revision checks (SC-03, SC-05, SC-10, SC-13, SC-16) compare with `--expected-revision`; without it they only
  require a 200 answer and record the revision they saw.
- Empty data passes: a fresh environment has no lines yet. The check proves the function answers, not its content.
- Not checked: payment-sim and the workers publish no port. The post-deploy check (`check-dev-environment.sh post`)
  already covers their replicas and payment-sim's readiness.
- The whole list is retried until every check passes or `--attempts` (6) runs out, `--interval` (5 s) apart, so a
  service that is still starting does not fail the deployment.
- Output: every check with its URL, status, observed revision, result and the error text; `--out` writes JSON,
  `--summary` appends Markdown (the GitHub step summary). Exit 0 all passed, 1 a check failed, 2 usage error.
- Host and ports: `SMOKE_HOST` (127.0.0.1) and `SMOKE_PORTS` (`web=8080 core=8001 ticketing=8000 notifications=8002
  occupancy=8003`, the published ports of `deploy/stack/dev.yml`).
- NFR-052 (MET-115): a 301/302/307/308 answer is followed once, only to `https://` on the same host, verified with
  `SMOKE_CA_FILE` when set. Any other redirect is not followed, so the check fails.

`promotion-check.sh smoke` (MET-141, readiness only) stays as it is; the new step runs after it.

## 2. Last known good (`scripts/deploy/rollback.sh record`)

Runs right after a passed smoke check (D-2), in `verify-dev` and in `deploy-prod`. A failed smoke check fails the job
before this step, so the record is not touched.

- Checks that every application service of the stack file runs `ghcr.io/${REPO}/<image>:${TAG}`; otherwise exits 1
  without writing.
- State directory: `DEPLOY_STATE_DIR` (default `$HOME/.metro-deploy/<STACK_NAME>`) on the environment's own host,
  so dev and prod each have their own:
  - `known-good/<sha>/images.txt`: `<image reference> <image id>` per application image. The image id is the
    content digest of the image configuration: equal for a locally built image and for the same image pulled again
    from GHCR, so it identifies the artefact even after the local copy was pruned.
  - `known-good/<sha>/stack/`: copies of the stack files used (`STACK_FILES`, for prod with `prod.override.yml`),
    so a rollback does not need the old commit checked out.
  - `known-good/<sha>/record.txt`: commit, repository, stack, time, CI run URL.
  - `last-known-good`: the sha, replaced atomically (`mv`) only after the directory above is complete.
  - `history.log`: one appended line per recorded version and per rollback (time, event, sha, run).

## 3. Rollback (`scripts/deploy/rollback.sh rollback`)

Manual (D-3). The operator runs it on the environment's host, from a checkout of the repository, as the user that owns
the state directory (the runner user) or with `DEPLOY_STATE_DIR` set.

1. Read `last-known-good`; no record → exit 1, nothing changed.
2. For each recorded image: if it is not present, `docker pull` it (GHCR login needed). Its image id must equal the
   record. Any missing or different image → exit 1 before anything is deployed.
3. Every `${NAME}` (without a default) in the recorded stack files other than `REPO` and `TAG` must be set in the
   environment (for prod: `PROD_PUBLIC_HOST`). Otherwise exit 1 before deploying.
4. `docker stack deploy --resolve-image never -c <recorded stack files> <STACK_NAME>` with `TAG=<sha>`. Migrations are
   **not** run: schema changes are expand/contract, so the older image works on the newer schema (NFR-098 record).
5. `check-dev-environment.sh post` (`ENV_LABEL` passed through), then `smoke_check.py --expected-revision <sha>`.
6. Result record in `--out` (default `./rollback-<UTC time>`): `rollback.txt` (from which versions to which sha, each
   step's exit code, times) and `smoke.json`. One line in `history.log`. Exit 0 only if the deploy, the post-deploy
   check and the smoke check all passed.

`rollback.sh show` prints the last known good and the history.

Per-service rollback (`docker service rollback`) stays documented for a single bad service; the whole-stack rollback
above is the recovery path for an unsuccessful deployment, because it returns every component to one verified commit.

## 4. Exercise (`tests/system/run_smoke_rollback.py`, D-4)

Reuses `scripts/infra/dind_exercise.py`: a privileged docker:dind container, `setup-dev-host.sh` with generated dummy
secrets, the `deploy-dev` steps of `ci.yml`. Images are built from this checkout with `GIT_SHA` set to a synthetic
40-hex revision per version, so `/health/version` reports it:

| Version | Images | Expected |
|---|---|---|
| A | every image, revision `aaaa…` | deploy, smoke passes, recorded as last known good |
| B | every image, revision `bbbb…` | deploy (new version), smoke passes, recorded: last known good moves to B |
| C | every image, revision `cccc…`; ticketing-service also gets `DJANGO_SETTINGS_MODULE=config.nfr098_broken` (cannot start) | deploy: Swarm rolls ticketing back to B on its own, the stack is mixed (core at C, ticketing at B). The smoke check with expected C fails; last known good stays B |
| recovery | `rollback.sh rollback` | every component reports B, smoke check passes with expected B |

The evidence JSON records each smoke result, the running revision of every component per phase, the
`last-known-good` value after each phase, the rollback result record and every command.
