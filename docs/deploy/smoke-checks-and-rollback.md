# Deployment smoke checks and rollback (NFR-073)

MET-128. Spec: [.ai/sdd/specs/deployment-smoke-rollback/](../../.ai/sdd/specs/deployment-smoke-rollback/).
MET-148 adds [automatic accepted-release recovery](deployment-recovery.md); coordinator-managed releases use that record and lock. The legacy manual format below is not automatically imported as verified acceptance.

Exercise and results: [nfr-073-smoke-rollback.md](../testing/nfr-073-smoke-rollback.md).

How an operator checks that a deployment works and returns an unsuccessful one to the last version that worked.
This adds to the rollout policy of [NFR-098](../decisions/nfr-098-deployment-strategy.md). Swarm already rolls a
single service back when its new task does not become healthy. What Swarm cannot see is a deployment that is healthy
but wrong, for example:
- the stack runs mixed versions after one service rolled back;
- a database is unreachable;
- an essential endpoint fails.

The smoke check finds those. The rollback goes back to the last version that passed it.

## 1. Smoke checks

`scripts/deploy/smoke_check.py` runs after every deployment, in `verify-dev` (dev) and `deploy-prod` (production),
right after the readiness check `promotion-check.sh smoke`.
- Every check is a `GET` through the published ports, so it sees what a user sees.
- No check writes data, so it is safe in production (decision D-1).

| Check | Component | Request | Passes when |
|---|---|---|---|
| SC-01 | web | `GET :8080/` | 200 HTML: the web application is served |
| SC-02 | web | `GET :8080/api/core/v1/lines` | 200 JSON: the web ingress reaches core-backend |
| SC-03 | web | `GET :8080/version.json` | revision = the deployed commit |
| SC-04 | core-backend | `GET :8001/health/ready` | 200: database reachable |
| SC-05 | core-backend | `GET :8001/health/version` | revision = the deployed commit |
| SC-06, SC-07 | core-backend | `GET :8001/api/core/v1/lines`, `…/stops` | 200 JSON: network consultation |
| SC-08 | core-backend | `GET :8001/api/core/v1/auth/jwks` | 200 with at least one key: tokens can be verified |
| SC-09 | ticketing-service | `GET :8000/health/ready` | 200 |
| SC-10 | ticketing-service | `GET :8000/health/version` | revision = the deployed commit |
| SC-11 | ticketing-service | `GET :8000/api/ticketing/v1/ticket-types` | 200 JSON: ticket catalogue |
| SC-12 | notification-service | `GET :8002/health/ready` | 200 |
| SC-13 | notification-service | `GET :8002/health/version` | revision = the deployed commit |
| SC-14 | notification-service | `GET :8002/api/notifications/v1/inbox`, no token | 401 with the error shape: API and authentication answer |
| SC-15 | occupancy-service | `GET :8003/health/ready` | 200 |
| SC-16 | occupancy-service | `GET :8003/health/version` | revision = the deployed commit |
| SC-17 | occupancy-service | `GET :8003/api/occupancy/v1/trips/<nil uuid>/expected-crowding?serviceDate=<today>` | 200 JSON with `expectedCrowding`: public crowding, a database read |

**Behaviour:**
- Empty data passes. The checks prove that each function answers, not what the data contains.
- The list is retried for up to 6 attempts, 5 s apart.
- Any failure fails the job.
- The JSON result is kept as the CI artefact `smoke-check-dev` or `smoke-check-prod` (90 days), and the table is
  added to the job summary.

**Not smoke-checked (D-1):**
- Purchase and ticket validation, which would need test accounts and would write records.
- payment-sim and the workers, which publish no port. `check-dev-environment.sh post` covers their replicas and
  payment-sim's readiness.

**Run by hand** on the host:

```bash
python3 scripts/deploy/smoke_check.py --expected-revision <sha> --out smoke.json
```

Without `--expected-revision`, it records the revision each component reports instead of comparing it. For other
ports or another host, set `SMOKE_HOST` and `SMOKE_PORTS` (`web=8080 core=8001 ticketing=8000 notifications=8002
occupancy=8003`). With TLS on (NFR-052), the web's plain HTTP port answers 308; the web checks follow one redirect to
`https://` on the same host. `SMOKE_CA_FILE` verifies its certificate; without it the result says "TLS not verified".

## 2. Last known good

The known valid version is **the last commit whose smoke check passed on that environment** (decision D-2). The step
"Record … last known good" runs only after the smoke check passed, as `bash scripts/deploy/rollback.sh record`:
- It refuses (exit 1, nothing changed) if any application service does not run that commit.
- It writes to `DEPLOY_STATE_DIR` on the environment's own host. The default is `$HOME/.metro-deploy/metro` of the
  runner user.

| File | Content |
|---|---|
| `last-known-good` | the commit SHA, replaced only after its record is complete |
| `known-good/<sha>/images.txt` | image reference and image id of every application image |
| `known-good/<sha>/stack/` | the stack files it was deployed with (prod: `dev.yml` and `prod.override.yml`) |
| `known-good/<sha>/record.txt` | commit, repository, stack, time, CI run |
| `history.log` | one line per recorded version and per rollback |

`bash scripts/deploy/rollback.sh show` prints the last known good and the history.

## 3. Rolling back an unsuccessful deployment

The rollback is manual (decision D-3); the pipeline does not roll back on its own. Use it when the deployment job
failed after `docker stack deploy`, or when a problem shows up later:
- a failed smoke check;
- a mixed-version stack;
- a failing post-deploy check.

On the environment's host, from a checkout of the repository at the current `main` (only the scripts are used; the
stack files come from the record), as the runner user:

```bash
bash scripts/deploy/rollback.sh show
```

```bash
docker login ghcr.io
```

```bash
bash scripts/deploy/rollback.sh rollback ./rollback-record
```

**On production, also** export `PROD_PUBLIC_HOST`, which the recorded `prod.override.yml` needs. The value is the
GitHub variable of the `production` environment. The rollback refuses to deploy while a stack variable is unset.
Also run `export ENV_LABEL=Prod` so that the post-deploy check reports for Prod.

**What it does:**
1. Reads the last known good. If there is none, it exits 1 and changes nothing.
2. Checks every recorded image by its image id. An image that is no longer present, for example because the
   deployment job prunes images older than 24 h, is pulled again from GHCR. This is why `docker login` comes first.
   If an image is missing or has a different id, it exits 1 before deploying.
3. Runs `docker stack deploy --resolve-image never` with the recorded stack files and `TAG=<last known good>`.
   **No migrations run:** schemas follow expand/contract, so the older images work on the newer schema
   ([NFR-098 record](../decisions/nfr-098-deployment-strategy.md), section 4).
4. Rechecks: first `check-dev-environment.sh post`, then the smoke check against the last known good revision.
5. Writes `rollback.txt` (from which versions, to which commit, each step's exit code, result) and `smoke.json` in
   the output folder. It also appends to `history.log`.

**Exit code:** 0 only if the deployment, the post-deploy check and the smoke check all passed.

**Keep the output folder** as the record of the recovery (NFR-087). For example, attach it to the incident issue.

**After a rollback:**
- Services that only the newer stack file added keep running; remove them with `docker service rm metro_<service>`.
- Volumes and data are untouched.
- The next push to `main` deploys normally. Fix forward with a new commit; do not re-run the failed one.

**Other rollback paths:**
- **One service:** `docker service rollback metro_<service>`, as in [dev-environment.md](dev-environment.md),
  "Rollback". Use it when a single service is wrong and the rest of the stack is on the right version.
- **A commit other than the last known good:** `REPO=<repo> TAG=<sha> docker stack deploy …` from a checkout of
  that commit, as in [dev-environment.md](dev-environment.md). This runs no image check and no recheck. Run
  `smoke_check.py --expected-revision <sha>` afterwards.

## 4. Limitations

- **Read-only checks only.** A defect that only affects writes (purchase, validation, notification delivery) is not
  caught by the smoke check (D-1). The test levels in CI and the integration tests remain the evidence for those.
- **Automatic recovery:** MET-148 now wraps dev/prod deployment with acceptance and recovery; see [the procedure](deployment-recovery.md). Failed candidates stay red, with a separate recovery result. No external alert channel is added.
- **State on the host.** The record lives on the dev and prod VM of the runner user. If the host is rebuilt, the
  record is gone until the next deployment passes; until then use the "other commit" path above. Which user runs the
  runner on each VM is set by provisioning (MET-143) and was not checked here.
- **`python3` on the prod runner.** `deploy-dev` already uses `python3` on the dev runner; the prod runner is assumed
  to have it as well (same provisioning). Not verified on the prod VM.
- **Exercised on a throw-away docker:dind Swarm, not on the VMs** (decision D-4). See the
  [exercise](../testing/nfr-073-smoke-rollback.md).
