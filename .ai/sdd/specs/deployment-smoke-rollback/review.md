# MET-128 review

Self-review by the implementing agent, 2026-12-10. Human review pending.

| Requirement | Evidence | State |
|---|---|---|
| SR-01 | `smoke_check.py` `CHECKS`; design table; procedure doc; tests (read-only, coverage, ports, documented ids) | met |
| SR-02 | tests: mixed revision fails; revisions recorded without an expected one | met |
| SR-03 | `verify-dev` and `deploy-prod` steps; workflow tests; artefacts `smoke-check-dev`/`-prod` (90 days) | met in definition; not yet observed on a real CI run |
| SR-04 | `rollback.sh record`; tests; step without `if:` after the smoke step | met in tests; not yet run on a VM |
| SR-05 | `rollback.sh rollback`; tests with a fake `docker`; Swarm status after redeploy checked on Docker 29.9.3 | met in tests; real-Swarm run pending (SR-07) |
| SR-06 | tests: no record, missing image, different image id, unset stack variable: nothing deployed | met |
| SR-07 | `tests/system/run_smoke_rollback.py` written | **open**: not run (no IPVS in the agent sandbox); see `docs/testing/nfr-073-smoke-rollback.md` |

Deviations from the spec: none in scope. The exercise skips the `verify-dev` step "Check that dev runs this commit
and record the image digests" (no registry in docker:dind, so there are no registry digests); the NFR-073 steps do
not depend on it.

Open for the team:
- Run the exercise on a machine with Docker and commit the evidence (SR-07).
- Confirm the runner user and `python3` on the dev and prod VMs (state directory default `$HOME/.metro-deploy`).
- The existing MET-141 path "re-run the Promote to production run of an older commit" also updates the prod last
  known good once its smoke check passes; both rollback paths are documented.
