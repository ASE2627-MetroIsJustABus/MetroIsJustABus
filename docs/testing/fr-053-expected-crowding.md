# FR-053 · Public Expected Crowding Based on Historical Boardings (MET-44)

## Implementation Summary

- **Engine (`apps/occupancy-service/occupancy/crowding.py`):**
  - `classify_day_type`: classifies `service_date` into `WEEKDAY` (Mon–Fri) or `WEEKEND` (Sat–Sun).
  - `resolve_departure_hour_bucket`: converts UTC first-stop `scheduled_departure_at` to local operating hour (`0..23`) in `OPERATING_TIMEZONE` (`Europe/Lisbon`, DST-aware).
  - `classify_crowding_level` & `compute_historical_crowding`: maps mean historical boarding-to-capacity ratio using `CrowdingPolicy` defaults (`lookback_days=28`, `min_samples=3`, `LOW < 0.50`, `0.50 <= MEDIUM < 0.80`, `HIGH >= 0.80`); returns `STALE` when projection freshness fails (`is_stale=True` or expired `last_synced_at` via `resolve_completeness`) and `UNKNOWN` when trip/stops are missing, cancelled, or `< min_samples` `COMPLETE` observations exist (never `0` or `LOW`).
  - `select_matching_historical_ratios`: uses a single `Subquery` annotation for each candidate trip's minimum-position `scheduled_departure_at` plus one `OccupancyEstimate` query (2 queries total, avoiding N+1 queries across the 28-day window).
- **Public Endpoint & OpenAPI Contract (`A-11` / `MET-164`):**
  - `GET /api/occupancy/v1/trips/{trip_id}/expected-crowding?serviceDate=YYYY-MM-DD` (`PublicTripExpectedCrowdingView` with `AllowAny`, `authentication_classes=[]`).
  - `PublicExpectedCrowdingResponseSerializer` allowlists only `tripId`, `serviceDate`, `lineId`, `expectedCrowding`, `basis`, `isHistoricalEstimate`, `alightingTracked`, `explanation`, and `computedAt`, excluding `capacity`, `estimatedBoardings`, `estimatedAvailableCapacity`, `sampleCount`, attribution counts, and personal/validator identifiers.
  - Regenerated and verified [contracts/openapi/occupancy.v1.json](../../contracts/openapi/occupancy.v1.json) and added the route to `PUBLIC` in [test_nfr050_endpoint_inventory.py](../../apps/occupancy-service/common/tests/test_nfr050_endpoint_inventory.py).

## Acceptance Criteria Verification

Automated tests in [test_expected_crowding.py](../../apps/occupancy-service/occupancy/tests/test_expected_crowding.py) (`@pytest.mark.req("FR-053")`) verify:

1. **Day-type, timezone, and threshold classification:** Weekday/weekend classification, winter/summer `Europe/Lisbon` DST hour bucketing, and `LOW`/`MEDIUM`/`HIGH` boundary mapping.
2. **28-day matching & N+1 elimination:** Only `COMPLETE`, non-cancelled trips on the same `line_id`, day type, and departure hour within `[service_date - 28d, service_date - 1d]` are averaged, executed in 2 SQL queries (`django_assert_num_queries(2)`).
3. **Stale, cancelled, and insufficient-history honesty:** Missing projections, cancelled trips, and `< 3` historical samples return `UNKNOWN`; `is_stale=True` or expired `last_synced_at` returns `STALE`; every response carries `isHistoricalEstimate: true` and `alightingTracked: false`.
4. **Public access parity & privacy isolation (`A-11`):** Anonymous visitors and authenticated passengers receive identical responses on `/api/occupancy/v1/trips/{trip_id}/expected-crowding` with zero operational or personal fields leaked, missing `serviceDate` returns `400`, and `/api/occupancy/v1/staff/*` routes continue enforcing `401`/`403` for visitors and passengers (`test_nfr050_endpoint_inventory.py`).

## Observed Local Verification Results

- `uv run --locked --project apps/occupancy-service --group dev pytest apps/occupancy-service/occupancy/tests/test_expected_crowding.py apps/occupancy-service/common/tests/test_nfr050_endpoint_inventory.py -v`: **20 passed**.
- `apps/occupancy-service` full suite against throw-away `postgres:17` and `rabbitmq:4` containers (`DJANGO_SETTINGS_MODULE=config.settings`): `manage.py makemigrations --check --dry-run` (**No changes detected**) and `pytest -q --no-migrations -m "not system"` (**70 passed**).
- `contracts/generate_openapi.py --service occupancy --check` and full contract drift checks: **passed**.
- `uvx ruff@0.16.9 check .` and `uvx ruff@0.16.9 format --check .`: **passed** (**745 files** formatted prior to doc/evidence final check; re-verified after final edit).
- Guard suites (`tests/quality`, `tests/pipeline`, `tests/deployment`, `tests/architecture` — **232 passed**; `contracts/deployed/tests` — **4 passed**; `test_data01_safety.py` — **5 passed**; `test_nfr095_environment_separation.py` — **19 passed**).

## Unresolved Limitations & Split Scope

- **Provisional numerical parameters (`A-11`):** `DEFAULT_LOOKBACK_DAYS = 28`, `DEFAULT_MIN_SAMPLES = 3`, `DEFAULT_LOW_THRESHOLD = 0.50`, `DEFAULT_HIGH_THRESHOLD = 0.80`, and mean utilization aggregation in `CrowdingPolicy` remain provisional defaults pending formal team / teaching-staff confirmation per [ADR A-11](../../.ai/steering/decisions/A-11-public-expected-crowding.md).
- **Web UI integration (`apps/web`):** This PR delivers the `apps/occupancy-service` engine, public API endpoint, OpenAPI contract, and tests; rendering expected crowding in `apps/web` upcoming-trip views remains follow-up frontend work.
- **Full CI matrix:** Component test suites for unrelated services, `gitleaks`, `Trivy`, container builds, and full-stack Compose checks remain to run in GitHub Actions after push.
