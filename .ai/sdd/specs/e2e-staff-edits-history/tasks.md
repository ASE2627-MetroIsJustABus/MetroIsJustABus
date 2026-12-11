# Tasks — E2E-08 staff edits, preserved issued data and operational history (`MET-185`)

**Status:** Approved by the human on 2026-12-10 (implementation plan approved in the task conversation; AGENTS.md: no
code without approved tasks).
**Scope:** [requirements.md](requirements.md), [design.md](design.md). Scenario tests and evidence only; no product,
schema or contract changes.

| Task | Req / check | Scope | Done when |
|---|---|---|---|
| E8T-01 | E8-01, 02, 03, 06, 07, 09, 10 | `apps/core-backend/common/tests/test_e2e08_staff_edits_history.py`, `req` markers E2E-08 and the FR/NFR IDs | Passes under the core-backend CI command; ruff passes |
| E8T-02 | E8-04, 05, 09, 10 | `apps/ticketing-service/tickets/tests/test_e2e08_ticket_type_edits.py`, marked `integration`, `django_db` and `req` | Passes under the ticketing-service CI command on PostgreSQL 17; ruff passes |
| E8T-03 | E8-08, E8-10, E2E-08 | `docs/testing/e2e-08-staff-edits-history.md` (check matrix, test links, E2E-05 link, A-09 note, real results, follow-ups); update the MET-185 row of `.ai/sdd/specs/ticketing-tests.md` | Linked; status matches the real result |
| E8T-04 | NFR-110, NFR-111 | Row in `docs/ai-evidence/log.csv` | Row present, 18 columns |
| E8T-05 | — | Verification: ruff, core-backend and ticketing-service tests, verification-policy check, `scripts/ci-check.sh`, or a list of the gates not run | Exact commands and results reported |
