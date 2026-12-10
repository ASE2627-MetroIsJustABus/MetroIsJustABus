# MET-128 tasks

Authorisation: the human asked for MET-128 on 2026-12-10, answered the open questions (decisions D-1 to D-5 in
[requirements.md](requirements.md)) and approved writing this spec and implementing it on a branch. Human review is
pending. Follow spec → tests → code → review.

| ID | Task | Requirements | Done when |
|---|---|---|---|
| T-01 | Tests first: smoke check against fake components (all pass, each essential check failing, wrong revision, retry until ready, read-only), `rollback.sh` record and rollback with a fake `docker` (record only for the running tag, refusal without record, missing or different image, unset stack variable, deploy arguments, failing post/smoke check), workflow step order | SR-01..SR-06 | `tests/pipeline/test_nfr073_smoke_rollback.py` fails before the code exists |
| T-02 | `scripts/deploy/smoke_check.py` | SR-01, SR-02 | tests pass |
| T-03 | `scripts/deploy/rollback.sh` (`record`, `rollback`, `show`) | SR-04..SR-06 | tests pass |
| T-04 | `ci.yml` `verify-dev` and `promote-prod.yml` `deploy-prod`: smoke step, last-known-good record, smoke result artefact | SR-03, SR-04 | workflow tests pass |
| T-05 | Docs: `docs/deploy/smoke-checks-and-rollback.md` (check list, record, rollback procedure, limitations); links from dev-environment, production-promotion and the runbook | SR-01, SR-05 | `scripts/ci-check.sh` passes |
| T-06 | Exercise `tests/system/run_smoke_rollback.py` on docker:dind; results in `docs/testing/nfr-073-smoke-rollback/` and `docs/testing/nfr-073-smoke-rollback.md` | SR-07 | run passes, evidence committed |
| T-07 | Evidence: `review.md`, AI-evidence row, traceability note | NFR-087, NFR-110 | row added; limitations recorded |
