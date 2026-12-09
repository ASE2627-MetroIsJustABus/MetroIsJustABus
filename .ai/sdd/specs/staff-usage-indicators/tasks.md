# Tasks — Staff Aggregated Usage & Sales Indicators (`MET-68`)

**Owner:** Alexandre Faustino
**Status:** Approved for implementation

## Task Queue

| Task ID | Linear | Req | Scope | Depends On | Done When |
|---|---|---|---|---|---|
| **SUI-01** | `MET-68` | `FR-083`, `NFR-087` | Author `.ai/sdd/specs/staff-usage-indicators/` (`requirements.md`, `design.md`, `tasks.md`, `review.md`) and update cross-references in `.ai/sdd/specs/occupancy/` and `.ai/sdd/specs/ticketing-tests.md` | Confirmed `(A)` scope | Spec files committed and cross-linked |
| **SUI-02** | `MET-68` | `FR-083`, `FR-056`, `FR-101`, `NFR-033`, `NFR-055` | Write `@pytest.mark.req("FR-083")` tests first in `apps/occupancy-service/occupancy/tests/test_staff_analytics.py`, then implement `stop_hourly_boarding_counts` selector, `StopHourlyUsageQuerySerializer`, `StaffStopHourlyUsageResponseSerializer`, `StaffStopHourlyUsageAnalyticsView`, and `/api/occupancy/v1/staff/usage/stop-hours` route | `SUI-01`, `OCC-06` | All `occupancy-service` pytest, mypy, and migration checks pass |
| **SUI-03** | `MET-68` | `FR-083`, `FR-081`, `FR-101`, `FR-103`, `NFR-055` | Write `@pytest.mark.req("FR-083")` tests first in `apps/ticketing-service/purchases/tests/test_staff_sales_analytics.py`, then implement `ticket_sales_by_type` selector, `StaffSalesUsageQuerySerializer`, `StaffSalesUsageResponseSerializer`, `StaffSalesUsageAnalyticsView`, and `/api/ticketing/v1/staff/usage/sales` route | `SUI-01` | All `ticketing-service` pytest and migration checks pass |
| **SUI-04** | `MET-68` | `NFR-006`, `NFR-084`, `NFR-110`–`NFR-114` | Regenerate `contracts/openapi/occupancy.v1.json` and `contracts/openapi/ticketing.v1.json`, run `scripts/ci-check.sh` gates (`ruff`, `contracts`, `bandit`, `gitleaks`, component test suites), and record evidence in `review.md` and `docs/ai-evidence/log.csv` | `SUI-02`, `SUI-03` | Zero contract/migration drift and all CI gates green |
