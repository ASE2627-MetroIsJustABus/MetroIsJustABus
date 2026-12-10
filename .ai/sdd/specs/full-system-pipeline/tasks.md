# Tasks — full-system pipeline (NFR-090)

Authorised by the MET-138 issue (implementation of NFR-090 acceptance criteria). Human review pending.

| ID | Task | Done when |
|---|---|---|
| T-01 | Guard test with negative controls for pipeline coverage and blocking, and unit tests for the gate script, written first | tests fail on origin/main's ci.yml for the gaps in design.md |
| T-02 | `scripts/ci/pipeline_gate.py` | unit tests pass |
| T-03 | ci.yml: `architecture` job, full `build-images.needs`, `pipeline-gate`, `deploy-dev` behind the gate | guard tests pass; YAML parses |
| T-04 | `scripts/ci-check.sh` architecture gate; AGENTS.md command text | text matches script |
| T-05 | Evidence: `docs/testing/nfr-090-full-system-pipeline.md`, review.md, log.csv row | limitations recorded |
