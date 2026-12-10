# Occupancy & Capacity — Design

**Status:** aligned with `A-03` (`MET-156`), `DES-01` (`MET-169`), `NFR-005` (`MET-87`), and `.ai/steering/conventions.md`.

## 1. Component Responsibilities & Feed Architecture

`apps/occupancy-service` is an independently deployable Django + DRF service with its own PostgreSQL database (`occupancy`), `inbox_event` boundary, HTTP projection sync client (`CoreScheduleClient`), and long-running RabbitMQ consumer role (`consume_occupancy_events`).

- **No cross-service database queries (`NFR-004`, `NFR-032`):** Refers to `core-backend` trips, lines, route patterns, stops, and staff actors by UUID only.
- **Schedule & trip projection feed (`FR-050`, `FR-051`):**
  1. `CoreScheduleClient` (`occupancy/clients.py`, built on `common/http.py` with `1 s` connect / `3 s` read timeouts, bounded idempotent GET retries, and `X-Correlation-Id`) ingests active lines (`GET /api/core/v1/lines`) and dated schedules (`GET /api/core/v1/lines/{line_id}/schedule?serviceDate=YYYY-MM-DD`) into `TripScheduleProjection` and `TripStopProjection`.
  2. `manage.py sync_trip_projections` runs either one-shot (`--once`) or continuously (`--interval-seconds`, default < `OCCUPANCY_PROJECTION_STALE_AFTER_MINUTES`) so deployed instances populate projections automatically and keep `last_synced_at` fresh.
  3. On `ScheduleChanged` events from `core-backend`, `occupancy-service` refreshes the affected line's schedule via `CoreScheduleClient` (or marks affected projections `is_stale=True` if `core-backend` is unreachable).
  4. On `TripDelayed`, `TripCancelled`, `TripDiverted`, and `TripRestored` events, `occupancy-service` checks `[effectiveFrom, effectiveTo)` overlap against the trip's dated operating window, compares `disruption_version` / `occurred_at` without mutating the schedule `version`, updates `operational_status` and `delay_minutes`, shifts `TripStopProjection.effective_departure_at = scheduled_departure_at + delay_minutes`, and recalculates `OccupancyEstimate` in one `transaction.atomic()`.
- **No coupling to validation (`NFR-020`):** `ticketing-service` publishes anonymized `TicketValidated` v1 events (`validationId`, `validatorId`, `stopId`, `validatedAt`) via its transactional outbox; `OutboxPublisher` declares durable consumer queue bindings before publishing and orders pending rows by `("attempts", "created_at", "id")` so unroutable/failed rows never starve newer events.

## 2. Data Model & Concurrency (`occupancy` database)

All models extend `common.models.BaseModel` (`UUIDField` PK, UTC `created_at`, `updated_at`), with explicit `db_table`, `UniqueConstraint`, and `CheckConstraint`.

1. **`trip_schedule_projections`**
   - Unique `(trip_id, service_date)`, `line_id`, `line_code`, `route_pattern_id`, `public_identifier`, `vehicle_type_code` (nullable), `operational_status` (`ON_TIME`, `DELAYED`, `CANCELLED`, `DIVERTED`), `delay_minutes` (nullable), `version` (schedule snapshot version), `disruption_id` (nullable), `disruption_version` (int >= 0), `status_updated_at` (nullable UTC), `is_stale` (`False`), `last_synced_at` (UTC).
2. **`trip_stop_projections`**
   - `trip` (FK -> `TripScheduleProjection`), `stop_id` (`UUIDField`), `position`, `scheduled_departure_at` (UTC), `effective_departure_at` (UTC).
3. **`vehicle_type_capacities`**
   - `vehicle_type_code` (unique, `^[A-Za-z0-9_-]{1,64}$`), `capacity` (`1 <= capacity <= 1000`), `version`, `updated_by`.
4. **`trip_capacities`**
   - Unique `(trip_id, service_date)`, `capacity` (`1 <= capacity <= 1000`), `source` (`TRIP_OVERRIDE` | `VEHICLE_TYPE`), `vehicle_type_code` (nullable), `version`, `updated_by`.
   - **Confirmed Precedence (`FR-054`, `DES-01` §5, `A-03` §2.4):** `TRIP_OVERRIDE > VEHICLE_TYPE > UNKNOWN_CAPACITY`. Updating a `VehicleTypeCapacity` refreshes only non-overridden trips with `service_date >= operating_today(now)`; historical trips (`service_date < operating_today(now)`) keep their previously recorded capacity snapshot even on later estimate recalculations (`FR-103`). Per-trip overrides require an existing `TripScheduleProjection` for `(trip_id, service_date)` and return `404 TRIP_OCCUPANCY_NOT_FOUND` otherwise.
5. **`boarding_observations`** (append-only)
   - `event_id` (`UUIDField`, unique), `stop_id`, `validated_at` (UTC), `received_at` (UTC), `attributed` (bool), `allocation_mode` (`HISTORICAL_DEMAND` | `EQUAL_SHARE` | `UNATTRIBUTED`), `rule_version`.
6. **`boarding_attributions`** (append-only)
   - `observation` (FK -> `BoardingObservation`), `trip_id` (`UUIDField`), `service_date` (`DateField`), `line_id` (`UUIDField`), `weight` (`DecimalField(7, 6)`), `attributed_boardings` (`DecimalField(10, 6)`), `rule_version`.
   - Unique (`observation`, `trip_id`, `service_date`), `0 < weight <= 1`, and `CheckConstraint(attributed_boardings == weight)`. When a line has $m$ active candidate route patterns at a stop, its historical demand weight $d_{\text{line}}$ is split evenly ($d_{\text{line}} / m$) across those $m$ patterns so the line's total share remains proportional to $d_{\text{line}}$.
7. **`occupancy_estimates`**
   - Unique `(trip_id, service_date)`, `capacity` (nullable `1..1000`), `capacity_source` (nullable), `estimated_boardings` (nullable `DecimalField(10, 4)`, `null` when zero attributions exist), `estimated_available_capacity` (nullable int >= 0), `completeness` (`COMPLETE` | `UNKNOWN_CAPACITY` | `NO_BOARDING_DATA` | `STALE`), `is_estimated` (`True`), `alighting_tracked` (`False`), `as_of` (UTC), `rule_version`, `version`.
   - **Locking order (prevents PostgreSQL lost updates & override races):** Every estimate recalculation and trip override acquires `SELECT ... FOR UPDATE` on the trip's `OccupancyEstimate` row first (creating an anchor row inside a savepoint if absent) *before* reading `TripScheduleProjection`, `TripCapacity`, `VehicleTypeCapacity`, or `SUM(BoardingAttribution)`. First-creates on `VehicleTypeCapacity` and `TripCapacity` likewise use savepoint create + `SELECT ... FOR UPDATE` so concurrent staff writes serialize `version` and `StaffAuditLog.changes.previousCapacity`.
8. **`historical_demand_weights`**
   - Weights per `(stop_id, line_id, window_start_hour, window_end_hour)` (`weight > 0`), populated from historical `BoardingAttribution` aggregates via `refresh_historical_demand_weights` (`manage.py refresh_historical_demand_weights`).
9. **`staff_audit_logs`** (append-only, `NFR-057`) & **`inbox_event`** (`NFR-013`, `NFR-022`).

## 3. Broker Topology & REST API

- **AMQP (`metro.events`):** Consumer queue `occupancy-service.events`; bounded TTL retry queues `occupancy-service.events.retry.{1..3}` on `metro.events.retry` dead-lettering back exclusively to `occupancy-service.events`; dead-letter queue `occupancy-service.events.dlq` bound on `metro.events.dlx` strictly with `routing_key="occupancy-service.events.dlq"` (no `#` wildcard).
- **REST API (`/api/occupancy/v1/...`, existing numeric domain APIs remain `IsStaff`; public expected crowding uses a separate allowlisted `AllowAny` DTO per `A-11`):**
  - `GET /api/occupancy/v1/trips/{trip_id}/expected-crowding?serviceDate=YYYY-MM-DD` (`AllowAny`, public coarse `LOW`/`MEDIUM`/`HIGH`/`UNKNOWN`/`STALE` DTO)
  - `GET /api/occupancy/v1/staff/trips` & `GET /api/occupancy/v1/staff/trips/{trip_id}?serviceDate=YYYY-MM-DD`
  - `GET /api/occupancy/v1/staff/vehicle-types` & `PUT /api/occupancy/v1/staff/vehicle-types/{vehicle_type_code}`
  - `PUT /api/occupancy/v1/staff/trips/{trip_id}/capacity?serviceDate=YYYY-MM-DD`
  - `GET /api/occupancy/v1/staff/usage/stops`, `GET /api/occupancy/v1/staff/usage/stop-hours`, `GET /api/occupancy/v1/staff/usage/trips`, `GET /api/occupancy/v1/staff/usage/peaks`
  - `GET /health/live`, `GET /health/ready`, `GET /api/occupancy/v1/schema`

## 4. Deployment & Operational Limitations

- `occupancy-service` images are built in CI and verified against real PostgreSQL 17 and RabbitMQ 4 service containers in the `test-occupancy` CI job, but `occupancy-db`, `occupancy-service`, `sync_trip_projections`, and `consume_occupancy_events` are not yet added to `deploy/stack/dev.yml` (pending one-time Swarm secret provisioning on the dev VM).
- [ADR A-11](../../../steering/decisions/A-11-public-expected-crowding.md) approves a shared visitor/passenger coarse historical view. Existing staff serializers/permissions stay intact; `GET /api/occupancy/v1/trips/{trip_id}/expected-crowding` exposes only the allowlisted public DTO (`LOW`/`MEDIUM`/`HIGH`/`UNKNOWN`/`STALE`; no public capacity, boarding totals, attribution counts, sample counts, or individual records). Provisional grouping/threshold defaults (`28d` lookback, `min_samples=3`, `<0.50`/`<0.80`) and `apps/web` integration remain subject to follow-up review.
