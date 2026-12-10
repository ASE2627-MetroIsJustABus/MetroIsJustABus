# MET-96 tasks

Authorised by the human who assigned MET-96 to the agent in this session (requirements and acceptance criteria
come from the Linear issue; no open assumption involved).

1. [x] Write requirements and design for NFR-020 isolation (this folder).
2. [x] Add the static isolation guard with negative controls (`tests/architecture/test_nfr020_failure_isolation.py`).
3. [x] Add the deployed outage/recovery runner and its pytest entry point
       (`tests/system/run_component_isolation.py`, `tests/system/component_isolation.py`,
       `tests/system/tests/test_component_isolation.py`).
4. [x] Run both on real containers, record the result in `docs/testing/nfr-020-component-isolation.md`.
5. [x] Add the deployed check to the `deployed-contracts` CI job next to NFR-022.
6. [x] Add the `docs/ai-evidence/log.csv` row and the review notes (`review.md`).
