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
