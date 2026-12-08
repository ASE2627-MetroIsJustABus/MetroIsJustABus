# Review Log — Staff Aggregated Usage & Sales Indicators (`MET-68`)

## 2026-12-08 — `FR-083` Implementation & Confirmed `(A)` Scope (`MET-68`)
- **Confirmed `(A)` Assumption Refinement (`Principle 11`):**
  - `FR-083` (*"Staff should see aggregated indicators (for example boardings per stop and hour, tickets sold per type)"*, v0.2 §2.9, `Pri: S`, `Source: Staff (A)`) is split cleanly along single-owner boundaries (`NFR-004`, `NFR-032`):
    1. `apps/occupancy-service`: `GET /api/occupancy/v1/staff/usage/stop-hours` (`IsStaff`) aggregates accepted entrance boardings (`BoardingObservation`) in SQL by `(stop_id, local_hour)` in `OPERATING_TIMEZONE` (`Europe/Lisbon`, `NFR-033`), reporting `boardings`, `attributedBoardings`, `unattributedBoardings`, dataset `totals`, `grouping: ["stopId", "hour"]`, `period`, and `FR-056` estimation metadata without fabricating line/trip fields (`A-13`).
    2. `apps/ticketing-service`: `GET /api/ticketing/v1/staff/usage/sales` (`IsStaff`) aggregates issued tickets from `COMPLETED` purchases (`PENDING` and `FAILED` excluded) in SQL by `(ticket_type_id, currency)` over `[from, to]`, summing frozen `Ticket.price_cents` (`FR-081`), including `0`-sale `ACTIVE` and `RETIRED` ticket types (`FR-103`), and reporting dataset `totals` (`totalTicketsSold`, `revenueByCurrency`), `grouping: ["ticketTypeId", "currency"]`, and `period`.
- **Database & Contract Compatibility:**
  - Zero schema changes or migrations required in either service (`makemigrations --check --dry-run` clean in both services).
  - Both OpenAPI v1 contract changes (`contracts/openapi/occupancy.v1.json` `+205/-0`, `contracts/openapi/ticketing.v1.json` `+240/-0`) are strictly additive `GET` endpoints under `/v1/staff/usage/...`.
- **Executed Verification Evidence:**
  - `uvx ruff check .` & `uvx ruff format --check .`: passed (568 files formatted).
  - `contracts` gate (`generate_events.py`, `generate_openapi.py`, `validate_events.py` 18 cases, `check_payment_contract.py` 4 cases, `check_event_contract.py`, `validate_asyncapi.py`), `deployed-contracts` assertion guards (`4 passed`), and `DATA-01` guards (`5 passed`): all passed.
  - `bandit` (`0` High/Critical findings) and `gitleaks` (`0` leaks across committed and uncommitted changes): passed.
  - `apps/occupancy-service` pytest (`27 passed`, including new `@pytest.mark.req("FR-083")` winter/summer Lisbon DST, period/stop filter, duplicate replay, RBAC, and `400` validation tests in `occupancy/tests/test_staff_analytics.py`): passed.
  - `apps/ticketing-service` pytest (`280 passed, 7 skipped`, including new `@pytest.mark.req("FR-083")` preserved-price, multi-currency, retired/zero-sale type, `PENDING`/`FAILED` exclusion, period/type/status filter, RBAC, and `400` validation tests in `purchases/tests/test_staff_sales_analytics.py` plus updated `FR-101` staff route inventory in `common/tests/test_permissions.py`): passed.
  - Note: Docker daemon was stopped locally during verification, so PostgreSQL 17 concurrency tests and RabbitMQ 4 broker integration tests remain to run in GitHub Actions CI (or locally via `bash scripts/ci-check.sh` once Docker is started).
- **Known Limitations:**
  - Staff UI screens in `apps/web` (currently a minimal passenger-only application) remain deferred, matching `MET-43` (`FR-052`) and `MET-65` (`FR-080`).
  - `occupancy-service` dev Swarm stack wiring (`deploy/stack/dev.yml`) remains tracked under `OCC-08` pending dev VM Swarm secret provisioning.
