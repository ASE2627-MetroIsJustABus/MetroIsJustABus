# Review Log — Occupancy & Capacity Service

## 2026-12-07 — Decision Alignment & PR Review Rework (`MET-41`..`MET-43`, `MET-45`..`MET-47`)
- **Decisions Confirmed:**
  - **A-03 (`MET-156`):** Entrance validations emit anonymized `TicketValidated` v1 (`validationId`, `validatorId`, `stopId`, `validatedAt`); occupancy is estimated (`isEstimated: true`, `alightingTracked: false`) with conserved `1.000000` attribution shares (`attributed_boardings == weight`).
  - **Capacity Precedence (`FR-054`, `DES-01` §5):** Confirmed `TRIP_OVERRIDE > VEHICLE_TYPE > UNKNOWN_CAPACITY`. Vehicle-type updates apply only to current and future `service_date` projections (`service_date >= operating_today`) and never rewrite historical trip capacity snapshots (`FR-103`).
  - **Missing Boarding Data & Freshness (`FR-050`, `NFR-024`, Principle 9):** Trips with zero recorded `BoardingAttribution` rows report `completeness = "NO_BOARDING_DATA"` with `estimatedBoardings: null` and `estimatedAvailableCapacity: null` instead of fabricating `0`. Completed historical service days synced after completion retain finalized projections without turning `STALE`.
  - **Concurrency & Broker Resilience (`FR-055`, `NFR-013`, `NFR-014`, `NFR-016`, `NFR-022`):** `OccupancyEstimate` is locked (`SELECT ... FOR UPDATE`, savepoint-created if absent) before reading capacities or summing attributions; `OutboxPublisher` prioritizes unattempted rows and declares durable consumer bindings; `OccupancyEventConsumer` uses bounded TTL retry queues (`{queue}.retry.1..3`) and queue-specific DLQ routing keys (`occupancy-service.events.dlq`, `notification-service.events.dlq`).
- **Known Limitations & Deployment Status:**
  - `core-backend` does not yet store or expose `vehicleTypeCode` on scheduled trips (`_trip_input_from_core_payload` leaves `vehicle_type_code=None`), so trips ingested solely from `core-backend` remain `UNKNOWN_CAPACITY` for vehicle-type defaults unless synced with a `vehicle_type_code` or given a per-trip override (`MET-45` Criterion 2 limitation).
  - `occupancy-service` is verified in CI against PostgreSQL 17 and RabbitMQ 4 service containers, and its container image is built in `build-images`, but `deploy/stack/dev.yml` deployment (`occupancy-db`, `occupancy-service`, `sync_trip_projections`, `consume_occupancy_events`) remains gated on provisioning external Swarm secrets on the dev VM (`OCC-08`).
  - Public passenger crowding endpoints (`FR-009`, `FR-053`) remain gated on `A-11` (`MET-164`, `OCC-07`).

## 2026-12-08 — PR #58 Review & Composite Key Alignment (`MET-45`)
- Aligned `TripCapacity` override operations (`PUT /api/occupancy/v1/staff/trips/{trip_id}/capacity?serviceDate=YYYY-MM-DD`) and `set_vehicle_type_capacity` refreshes with `(trip_id, service_date)` composite uniqueness merged from `MET-41`.
- Enforced strict integer parsing (`StrictIntegerField`) rejecting coerced strings (`"5"`) and floats (`5.0`) with `400 VALIDATION_ERROR`, returned `404 TRIP_OCCUPANCY_NOT_FOUND` when overriding an unknown `(trip_id, service_date)` without a `TripScheduleProjection`, and removed unreachable `422` responses from the capacity OpenAPI annotations.

## 2026-12-08 — Stop-by-Hour Boarding Indicator (`MET-68` / `FR-083`, `OCC-09`)
- Added `GET /api/occupancy/v1/staff/usage/stop-hours` (`IsStaff`) grouping accepted entrance boardings in SQL by `(stop_id, ExtractHour(validated_at, tzinfo=ZoneInfo(OPERATING_TIMEZONE)))` (`Europe/Lisbon`, `NFR-033`) with explicit `grouping: ["stopId", "hour"]`, `period` (`basis`, `from`, `to`), `totals`, and `FR-056` estimation metadata. Paired with `GET /api/ticketing/v1/staff/usage/sales` in `.ai/sdd/specs/staff-usage-indicators/`.

## 2026-12-09 — A-11 access/data policy decision (MET-164)

[ADR A-11](../../../steering/decisions/A-11-public-expected-crowding.md) records the human requester’s explicit policy-only approval. Visitors/passengers may share coarse historical estimates; operational numbers remain staff-only and no personal records are public. Missing/insufficient and stale are explicit, never zero/LOW. This supersedes older A-11-pending statements only for policy; it does not approve A-03 provenance or numerical algorithms or complete FR-053. Existing production routes/serializers remain unchanged. See [acceptance and delivery review](../../../../docs/testing/a11-public-crowding-review.md) for remaining implementation and actual checks.
