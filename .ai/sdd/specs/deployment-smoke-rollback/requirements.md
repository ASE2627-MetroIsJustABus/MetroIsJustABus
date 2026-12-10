# MET-128: deployment smoke checks and rollback — requirements

Source: NFR-073 (Requirements Specification v0.2, section 3.8, priority M): "The system shall let operators verify a
deployment (smoke checks) and roll back an unsuccessful one."
Related: NFR-098 (deployment strategy, MET-146: Swarm rolling update with automatic per-service rollback), NFR-093
(dev deployment and gated promotion, MET-141), NFR-094 (version traceability, `/health/version`), NFR-071 (health
endpoints, MET-126), NFR-100 (detect failed deployments and recover, MET-148, blocked by this issue).

Human decisions for this work (MET-128 session, 2026-12-10):
- D-1: smoke checks are **read-only**: consultation (network), ticket types, token verification keys, public
  expected crowding, readiness and the running version of every published component. They never create data, so
  they are safe in production. Purchase and validation are not smoke-checked (they would need test accounts and
  would write records).
- D-2: the **known valid version** is the last commit whose smoke check passed on that environment.
- D-3: rollback is **manual**: an operator runs one documented command. The pipeline does not roll back on its own
  (automatic recovery belongs to NFR-100, MET-148).
- D-4: the exercise runs on a throw-away docker:dind Swarm (the MET-145/MET-146 approach), not on the dev VM.
- D-5: the spec, tests, code, exercise and evidence are done on a branch for human review.

| ID | Requirement | Verified by |
|---|---|---|
| SR-01 | A versioned, documented list of smoke checks covers the essential functions of D-1 for every published component (web, core-backend, ticketing-service, notification-service, occupancy-service). Every check is an HTTP `GET`. | `scripts/deploy/smoke_check.py` (`CHECKS`); `docs/deploy/smoke-checks-and-rollback.md`; tests |
| SR-02 | When an expected revision is given, the smoke check fails if any published component reports another revision (`/health/version`, web `/version.json`). | tests (mixed-version stack fails) |
| SR-03 | The smoke check runs after every dev and every prod deployment and fails the job when a check fails. Its result (every check, observed status, revision, time) is kept as a CI artefact. | `verify-dev` and `deploy-prod` steps; workflow tests |
| SR-04 | Only a deployment whose smoke check passed is recorded as the environment's last known good: commit, image id of every application image, and the stack files it was deployed with. A failed check leaves the previous record unchanged. Every recorded version is also appended to a history. | `scripts/deploy/rollback.sh record`; tests; step order in the workflows |
| SR-05 | `scripts/deploy/rollback.sh rollback` redeploys the last known good: the recorded images (image ids checked before anything changes) with the recorded stack files, without running migrations. It then runs the post-deploy check and the smoke check against the recorded revision, and writes a result record. It exits non-zero if either check fails. | tests with a fake `docker`; exercise |
| SR-06 | Rollback changes nothing and exits non-zero when there is no last known good, or when a recorded image is missing or its image id differs from the record. | tests |
| SR-07 | An exercise validates a newly deployed version, forces a failed deployment that the smoke check detects, runs the rollback and proves the recovered running version and the essential functions. Its results are committed. | `tests/system/run_smoke_rollback.py`; `docs/testing/nfr-073-smoke-rollback.md` |

Out of scope: automatic rollback by the pipeline and alerting on a failed deployment (NFR-100, MET-148); write-path
smoke checks (purchase, validation; D-1); reversing database migrations (expand/contract, NFR-098 decision record);
removing services that the rolled-back stack file no longer names (documented, as for the existing manual rollback);
running the exercise on the dev or prod VM (D-4).
