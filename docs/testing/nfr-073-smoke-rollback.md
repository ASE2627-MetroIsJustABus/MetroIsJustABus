# NFR-073: deployment smoke checks and rollback, verification

NFR-073 (Must): "The system shall let operators verify a deployment (smoke checks) and roll back an unsuccessful
one."

- **Ticket:** MET-128, 2026-12-10.
- **Spec:** [.ai/sdd/specs/deployment-smoke-rollback/](../../.ai/sdd/specs/deployment-smoke-rollback/).
- **Procedure:** [docs/deploy/smoke-checks-and-rollback.md](../deploy/smoke-checks-and-rollback.md).

## Status

| Acceptance criterion (MET-128) | Status |
|---|---|
| A deployment has documented smoke checks for essential functionality | **Done.** 17 read-only checks (SC-01 to SC-17) in `scripts/deploy/smoke_check.py`, documented in the procedure. They run in `verify-dev` and `deploy-prod` and fail the job. Results are kept as CI artefacts for 90 days. |
| An unsuccessful deployment can be rolled back to a known valid version and rechecked; results retained | **Implemented and tested with a fake Docker.** `scripts/deploy/rollback.sh` records the last known good after a passed smoke check, rolls back to it, and rechecks it. It writes `rollback.txt`, `smoke.json` and `history.log`. |
| Validate a new version, force a failed deployment, recover, and prove the recovered version and essential functions | **Exercise written, not yet run.** See "Exercise" below. |

## Automated tests (run here)

`tests/pipeline/test_nfr073_smoke_rollback.py` has 37 tests, all marked `req("NFR-073")`. It runs in the
`pipeline-guards` CI job and with `scripts/ci-check.sh`.

**Smoke check,** run against five local HTTP servers that stand in for the published components:
- every check is a `GET`, and the servers saw only GETs;
- every component has a version check and an essential-function check;
- the default ports are the ports `deploy/stack/dev.yml` publishes;
- a healthy stack on the expected revision passes;
- each of the 12 non-version checks, made to fail, fails the run and is named in the output;
- a component on another revision fails (the mixed stack);
- an empty JWKS fails, and an inbox that answers an anonymous caller fails;
- an unreachable component fails;
- a service that is still starting passes after retries;
- the summary is appended.

**rollback.sh,** run with a fake `docker` on `PATH` that logs every call:
- `record` stores only the commit the stack runs, and refuses a mixed stack, leaving the last known good unchanged;
- a newer passing version replaces the last known good;
- `rollback` with no record deploys nothing;
- `rollback` deploys the recorded commit with the recorded stack files, `--resolve-image never` and no migration,
  then rechecks against that revision and writes the record;
- a pruned image is pulled again and its id is checked;
- a missing image or one with a different id is refused before deploying;
- an unset `PROD_PUBLIC_HOST` is refused before deploying, and once it is set the prod override is used;
- a failing deploy, post-deploy check or smoke check makes the rollback fail and is recorded.

**Workflows:**
- in both `verify-dev` and `deploy-prod`, the order is readiness smoke → NFR-073 smoke → record;
- the record step has no `if:`, so it runs only after a passed smoke check;
- the smoke result is uploaded with `if: always()` and kept for 90 days;
- prod records both stack files.

**Python compatibility:** `smoke_check.py` was also run under Python 3.9 (`python:3.9-alpine`) to confirm it starts on
an older system `python3`.

## Swarm behaviour checked here

This Docker 29.9.3 host started a single-node Swarm, but had no IPVS in its kernel, so there was no routing mesh.
One question did not need the routing mesh, so it was checked here:

> If Swarm has already rolled a service back to the last known good spec, does redeploying that spec leave its
> status at `rollback_completed`? If so, the post-deploy check (`update rolled back`) would fail every rollback.

**Result:**
- After an automatic rollback, the state was `rollback_completed`.
- A `docker stack deploy` of the same spec cleared it: `UpdateStatus` became `null`, and no new task was started.
- So the post-deploy check after a rollback is not blocked by the earlier automatic rollback.

## Exercise (pending)

[tests/system/run_smoke_rollback.py](../../tests/system/run_smoke_rollback.py) runs on a throw-away docker:dind
Swarm (decision D-4), like the [NFR-098 demonstration](nfr-098-deployment-strategy.md). It runs the committed
`deploy-dev` and `verify-dev` steps in order.

| Phase | What happens | Expected |
|---|---|---|
| A | first deployment | smoke passes; last known good A |
| B | new version | smoke passes; every component reports B; last known good B |
| C | core-backend cannot start | Swarm rolls core back on its own; the post-deploy check fails `deploy-dev`; an operator smoke check against C fails SC-05; last known good stays B |
| recovery | `rollback.sh rollback` | every service runs B and every component reports B; the essential functions pass |
| D | ticketing-service:D is the B image (wrong artefact) | `deploy-dev` passes; the NFR-073 smoke check fails SC-10 only; last known good stays B |
| recovery | `rollback.sh rollback` | as above |

**Why it was not run:**
- The agent's sandbox has no IPVS, so Swarm's routing mesh (published ports, service VIPs) does not work there.
- A docker:dind Swarm uses the same kernel.
- Image builds there also fail TLS verification behind the sandbox's proxy.

**To run it:** on a machine with Docker that supports Swarm (the NFR-098 demo ran on a developer machine), run:

```bash
uv run tests/system/run_smoke_rollback.py --out docs/testing/nfr-073-smoke-rollback/smoke-rollback.json
```

It exits 0 when all 6 checks pass. Commit the JSON, and replace this section with the observed results (phase
times, the failed checks of C and D, the rollback records and the final versions).

## Limitations

- **The exercise has not been run** (see above). Until it has, the third acceptance criterion is not met.
- **Read-only smoke checks** (decision D-1): a defect that affects only writes (purchase, validation, notification
  delivery) is not caught by them.
- **Manual rollback** (decision D-3): no automatic rollback and no alert. These are NFR-100 (MET-148).
- **The last known good is a file on the runner's host,** default `$HOME/.metro-deploy/metro`.
  - Not checked: which user runs the runner on the dev and prod VMs, and that the prod runner has `python3`.
  - The record exists only after the first deployment that passes with this change. Until then, `rollback.sh`
    reports that there is no record.
- **Not checked by the smoke check:** payment-sim and the workers, which publish no port. Their replicas and
  payment-sim's readiness are covered by the post-deploy check.
