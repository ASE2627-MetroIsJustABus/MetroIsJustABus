# Occupancy & Capacity — Requirements

**Status:** aligned with `A-03` (`MET-156`, Done), `DES-01` (`MET-169`, Done), `NFR-005` (`MET-87`, Done).
**Component:** `apps/occupancy-service`
**Sources:** Requirements Specification v0.2 (`FR-050`–`FR-056`, `FR-009`, `FR-083`, `FR-101`, `FR-103`, `NFR-012`–`NFR-016`, `NFR-020`–`NFR-024`, `NFR-033`, `NFR-056`, `NFR-057`, `NFR-087`), steering files in `.ai/steering/`.

## 1. Feature description

> As an **operational staff member** or **system consumer**, I need each scheduled trip to maintain a configurable total capacity and an explicitly estimated occupancy derived from anonymized entrance boardings (`TicketValidated`), while never fabricating zero occupancy when boarding data is absent and never confusing estimates with measured onboard headcounts.

### In scope
- **Capacity & estimates per trip (`FR-050` / `MET-41`):** Ingest dated scheduled trips from `core-backend` via explicit HTTP/event boundaries; store total capacity separately from boarding-derived `estimated_boardings` and derived `estimated_available_capacity`; report explicit completeness (`COMPLETE`, `UNKNOWN_CAPACITY`, `NO_BOARDING_DATA`, `STALE`) with `null` estimates when no boarding observations have been attributed.
- **Staff capacity configuration (`FR-054` / `MET-45`):** Staff endpoints to define/update vehicle-type default capacities and per-trip capacity overrides (`1 <= capacity <= 1000`, `vehicleTypeCode` matching `^[A-Za-z0-9_-]{1,64}$`), with confirmed precedence (`TRIP_OVERRIDE > VEHICLE_TYPE > UNKNOWN_CAPACITY`), historical snapshot preservation for past service dates (`FR-103`), concurrency-safe audit trail (`NFR-057`), and row-locked estimate recalculation.
- **Boarding attribution (`FR-051` / `MET-42`):** Consume anonymized `TicketValidated` v1 events (`validationId`, `validatorId`, `stopId`, `validatedAt` only — documented in AsyncAPI and JSON Schema), match eligible non-cancelled trips within `ATTRIBUTION_WINDOW_MINUTES` (default 60 min) using `A-03` (`effective_departure_at >= validated_at`), split `1.0` total boarding across candidate departures using historical-demand weights (splitting a line's weight evenly across its active candidate route patterns) or `1/k` equal-share fallback, refresh historical demand weights from recorded attributions, and apply `ScheduleChanged` / `Trip*` operational events (`delayMinutes`, `[effectiveFrom, effectiveTo)` scope, source version ordering).
- **Idempotent & resilient occupancy updates (`FR-055` / `MET-46`):** Enforce `event_id` uniqueness atomically across `inbox_event` + domain updates, serialize concurrent updates with row-level locking on `OccupancyEstimate` before aggregating, retry transient failures through bounded TTL retry queues (`{queue}.retry.{n}`), and isolate dead-letter routing per consumer queue (`{queue}.dlq`).
- **Estimation honesty (`FR-056` / `MET-47`):** Explicitly mark every response with `isEstimated: true`, `alightingTracked: false`, `estimationNote`, `allocationModes`, `asOf`, `ruleVersion`, and `completeness`; never claim measured onboard counts or legal over-capacity detection.
- **Staff usage & historical analytics (`FR-052` / `MET-43`, `FR-083` / `MET-68`):** Query boardings per stop and period (breaking down attributed vs. unattributed entrance observations), boardings grouped by stop and local operating hour (`GET /api/occupancy/v1/staff/usage/stop-hours`, `Europe/Lisbon`), busiest trips with reconciled capacity and estimated available capacity, and peak hours in `OPERATING_TIMEZONE` (`Europe/Lisbon`). Ticket-sales aggregation (`FR-083`) is owned by `ticketing-service` (see `.ai/sdd/specs/staff-usage-indicators/`).

### Pending assumption-gated scope
- **Public historical expected crowding (`FR-053` / `MET-44`):** Gated by open assumption **`A-11` (`MET-164`)** — do not expose unapproved public crowding endpoints until `A-11` is resolved.

## 2. Functional requirements & rules

| ID | Requirement | Source | Pri | Linear |
|---|---|---|---|---|
| OCC-REQ-01 | Ingest dated scheduled trips from `core-backend` and maintain per-trip capacity separately from boarding-derived `estimated_boardings` (`null` when no attributions exist) and `estimated_available_capacity = max(0, capacity - round(estimated_boardings))` (`null` when capacity or boardings are unknown), with explicit `COMPLETE` / `UNKNOWN_CAPACITY` / `NO_BOARDING_DATA` / `STALE` completeness | FR-050, A-03, NFR-024 | M | MET-41 |
| OCC-REQ-02 | Staff (`IsStaff`) can configure vehicle-type capacities (`^[A-Za-z0-9_-]{1,64}$`) and per-trip overrides (`1 <= capacity <= 1000`); `TRIP_OVERRIDE` takes precedence over `VEHICLE_TYPE`; vehicle-type updates affect current and future `service_date` trips only without rewriting past historical snapshots; every change writes a concurrency-safe `StaffAuditLog` | FR-054, FR-101, FR-103, NFR-057 | M | MET-45 |
| OCC-REQ-03 | Attribute each accepted `TicketValidated` event to at most one earliest non-cancelled upcoming departure per `(line_id, route_pattern_id)` serving `stop_id` within `ATTRIBUTION_WINDOW_MINUTES` (`effective_departure_at >= validated_at`), conserving total share `1.000000` (`attributed_boardings == weight`) via `HISTORICAL_DEMAND` (line weight divided across that line's candidate patterns) or `EQUAL_SHARE` | FR-051, A-03, A-13, NFR-006 | M | MET-42 |
| OCC-REQ-04 | Process `TicketValidated`, `ScheduleChanged`, and `Trip*` events idempotently inside `transaction.atomic()`, locking `OccupancyEstimate` before reading capacities or summing attributions, ignoring out-of-order older `Trip*` versions, retrying transient errors via bounded retry queues, and dead-lettering poison/exhausted messages exclusively to `occupancy-service.events.dlq` | FR-055, NFR-013, NFR-014, NFR-016, NFR-022 | M | MET-46 |
| OCC-REQ-05 | Label all occupancy figures as estimates (`isEstimated: true`, `alightingTracked: false`, `estimationNote`, `allocationModes`, `asOf`, `ruleVersion`) and never claim real-time onboard load or over-capacity | FR-056, A-03 | M | MET-47 |
| OCC-REQ-06 | Expose staff analytics for boardings per stop & period, boardings per stop & local operating hour (`Europe/Lisbon`), busiest trips with capacity/estimates, and peak hours (`Europe/Lisbon`) reconciling against the underlying boarding dataset | FR-052, FR-083, FR-101, NFR-033 | M/S | MET-43, MET-68 |
| OCC-REQ-07 | Public historical crowding levels (`LOW`/`MEDIUM`/`HIGH`) for upcoming trips | FR-053, FR-009 | S/M | MET-44, MET-13 (gated on A-11 / MET-164) |

## 3. Freshness & validation rules

1. **Projection freshness (`NFR-024`, `A-03` §2.4.3):**
   - `sync_trip_projections` polls `core-backend` (`GET /api/core/v1/lines` and `GET /api/core/v1/lines/{line_id}/schedule?serviceDate=...`) on startup and at a periodic interval shorter than `OCCUPANCY_PROJECTION_STALE_AFTER_MINUTES` (default `60` minutes), refreshing `last_synced_at` even when the schedule revision has not changed; `ScheduleChanged` and `Trip*` events trigger immediate projection updates.
   - A trip reports `STALE` when no projection exists (`last_synced_at is None`), when `is_stale=True` (e.g. a `ScheduleChanged` refresh failed because `core-backend` was unreachable), or — for active/upcoming service dates — when `now - last_synced_at > OCCUPANCY_PROJECTION_STALE_AFTER_MINUTES`.
   - Historical trips whose `service_date < operating_today(now)` and whose projection was synced at or after the end of `service_date` in `OPERATING_TIMEZONE` (`Europe/Lisbon`) retain their finalized timetable snapshot and do not turn `STALE` merely because wall-clock time advances.
2. **Missing capacity vs. missing boarding data (`Principle 9`, `A-03` §2.4.3):**
   - When projection freshness holds but no `TripCapacity` or matching `VehicleTypeCapacity` is configured, `capacity = null`, `estimatedAvailableCapacity = null`, and `completeness = "UNKNOWN_CAPACITY"`.
   - When projection freshness and capacity hold, but zero `BoardingAttribution` rows have been recorded for the trip, `estimatedBoardings = null`, `estimatedAvailableCapacity = null`, and `completeness = "NO_BOARDING_DATA"` (never fabricating `0.0` boardings or full available capacity).
3. **Capacity input validation (`FR-054`):**
   - `capacity`: integer strictly between `1` and `1000` inclusive (`1 <= capacity <= 1000`); non-integers, booleans, `<= 0`, and `> 1000` (including 32-bit overflow values) return `400 VALIDATION_ERROR`.
   - `vehicleTypeCode`: trimmed ASCII identifier of 1 to 64 characters matching `^[A-Za-z0-9_-]{1,64}$`; blank or `> 64`-character values return `400 VALIDATION_ERROR`.
