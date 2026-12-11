# MET-141 tasks

Authorisation: the human requested spec and implementation of NFR-093 on 2026-12-09 and took decisions D-1 to
D-3 (requirements.md). Human review is pending. Follow spec → tests → code → review.

| ID | Task | Requirements | Done when |
|---|---|---|---|
| T-01 | Tests first: gate evaluation (pass, each required gate failing, missing, skipped, wrong SHA/event/branch), gate list coverage of `ci.yml`, promotion workflow structure, prod override, manifest record/verify | PP-1..PP-8 | `tests/pipeline` fail before the code exists |
| T-02 | `deploy/promotion-gates.yml` and `scripts/deploy/promotion_gate.py` | PP-3, PP-6, PP-9 | tests pass |
| T-03 | `scripts/deploy/promotion-check.sh` (`record`, `verify`, `smoke`) with an offline mode for tests | PP-2, PP-5 | tests pass |
| T-04 | `ci.yml`: `pipeline-gates` job, `verify-dev` job, dev environment stays automatic; ticketing migration moved to `scripts/deploy/run-ticketing-migrations.sh` with unchanged dev behaviour | PP-1, PP-2, PP-7 | workflow tests pass |
| T-05 | `.github/workflows/promote-prod.yml` and `deploy/stack/prod.override.yml` | PP-3..PP-9 | tests pass; `docker compose config` merges the two stack files |
| T-06 | Docs: `docs/deploy/production-promotion.md` (gates, one-time setup, exercise, limitations), links from dev docs, AGENTS.md command table, `scripts/ci-check.sh` gate | all | `scripts/ci-check.sh` passes |
| T-07 | Evidence: AI-evidence row; record which parts were run here and which need the prod VM | NFR-087, NFR-110 | row added |

## Integration and system validation before promotion (NFR-092)

Linear: MET-140. NFR-092 (Must): integration and system validation run before promotion, and a failing required
validation prevents it. Two stages: push to `main` → `deploy-dev`; CI success → `promote-prod` (gate, then
`deploy-prod`). Status: proposed with the implementation in the same pull request.

| ID | Task | Requirements | Done when |
|---|---|---|---|
| T-08 | Inventory per stage: which integration/system jobs must succeed before it and where that is enforced (`needs`, the NFR-090 `pipeline-gate`, the promotion gate) | NFR-092 | table in `docs/testing/nfr-092-promotion-gate.md` |
| T-09 | Gap: `integration-dev` (dev VM integration and system tests) ran beside `deploy-dev` and did not block it (CI runs 48537651661 and 48499848313 deployed to dev after it failed). Add it to `deploy-dev`'s `needs`; no other restructuring | NFR-092 | guard passes; `deploy-dev` waits for it |
| T-10 | Guards `tests/pipeline/test_nfr092_promotion_gate.py` (`@pytest.mark.req("NFR-092")`): every integration/system job precedes `deploy-dev` directly or via `pipeline-gate`; every one is a required promotion gate; the promotion gate refuses unless the CI run is a successful push to `main`; `pipeline_gate.py` blocks on a failed, cancelled or skipped integration/system job; negative controls remove a job from each chain | NFR-092 | tests pass; controls fail as expected |
| T-11 | Deliberate failure, local and reproducible: both gate scripts run on a recorded GitHub job list with one integration/system job failed (blocked, job named) and all green (passed); outputs kept in `docs/testing/nfr-092-promotion-gate/` | NFR-092 | `blocked.txt`, `passed.txt` |
| T-12 | Real records from the public GitHub API (blocked and successful CI runs, promote-prod runs), trimmed, in `github-runs.json`; doc and evidence row | NFR-092 | written |
