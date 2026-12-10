# Tasks — quality gates and versioned artefacts (MET-139, NFR-091)

Authorised by the human MET-139 request (2026-12-09); see `requirements.md`. Tests first (`tests/pipeline`).

| ID | Task | Done when |
|---|---|---|
| T-01 | Guard tests for AC-1..AC-7 in `tests/pipeline`, marked `req("NFR-091")` | tests fail on the old `ci.yml` |
| T-02 | `scripts/pipeline/artefacts.py` (`record`, `combine`, `promote`) with unit tests | tests pass |
| T-03 | `ci.yml`: `pipeline-guards` job; `build-images` needs every gate; web in the matrix; OCI labels; record digest per image | guard tests pass |
| T-04 | `ci.yml`: `artefact-manifest` job and `deploy-dev` promotion record; deploy needs the manifest | guard tests pass |
| T-05 | `scripts/ci-check.sh` gate, evidence page `docs/testing/nfr-091-quality-gates-artefacts.md`, AI evidence row | `bash scripts/ci-check.sh` passes |
