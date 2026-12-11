# System acceptance scenario: tasks (NFR-082)

NFR-082 (Must): automated system/E2E tests exercise complete scenarios across the deployed components, covering
representative consultation, purchase, validation and notification flows, passenger and staff workflows, and failure
and recovery; scenarios are traceable to requirements and execution results are retained. Linear: MET-131. Status:
proposed with the implementation in the same pull request; approved by xia on 2026-12-11 (PR #151 review).

| ID | Task | Done when |
|---|---|---|
| SE-T1 | `tests/system/run_acceptance_e2e.py`: reuses `demonstrate()` (task-owned Compose project from `distributed-architecture.compose.yml`, built from an isolated source snapshot, removed on success and failure) and the DATA-01 seed; every step goes through real HTTP to the deployed containers and also checks the persisted effect in the owning service | steps A1–A7 below pass in one run |
| SE-T2 | Steps: A1 consultation (FR-001/002/005/009), A2 passenger purchase (FR-020/021/031/032/034), A3 validation (FR-040/042/045), A4 occupancy (FR-050/051, NFR-031; recorded NOT COVERED while occupancy-service is absent from the Compose file), A5 staff disruption → notification (FR-060/064/069/090), A6 notification outage and recovery (NFR-021/023/025), A7 authorisation (FR-101/102) | evidence lists each step with requirement IDs, result and timings |
| SE-T3 | One live run; the evidence JSON (revision, image ids, per-step results, no secrets or tokens) kept in `docs/testing/nfr-082-system-e2e/`, scanned with gitleaks | kept and clean |
| SE-T4 | `docs/testing/nfr-082-system-e2e.md` (scenario table, command, complementary runners and Playwright specs, limitations); evidence log row; CI step only where other `run_*.py` scripts already run the same way | written |
