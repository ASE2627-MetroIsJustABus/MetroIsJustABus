# Review Log — Occupancy & Capacity Service

## 2026-12-07 — Decision Alignment & PR Review Rework (`MET-41`..`MET-43`, `MET-45`..`MET-47`)
- **Decisions Confirmed:**
  - **A-03 (`MET-156`):** Entrance validations emit anonymized `TicketValidated` v1 (`validationId`, `validatorId`, `stopId`, `validatedAt`); occupancy is estimated (`isEstimated: true`, `alightingTracked: false`) with conserved `1.000000` attribution shares (`attributed_boardings == weight`).
  - **Capacity Precedence (`FR-054`, `DES-01` §5):** Confirmed `TRIP_OVERRIDE > VEHICLE_TYPE > UNKNOWN_CAPACITY`. Vehicle-type updates apply only to current and future `service_date` projections (`service_date >= operating_today`) and never rewrite historical trip capacity snapshots (`FR-103`).
  - **Missing Boarding Data & Freshness (`FR-050`, `NFR-024`, Principle 9):** Trips with zero recorded `BoardingAttribution` rows report `completeness = "NO_BOARDING_DATA"` with `estimatedBoardings: null` and `estimatedAvailableCapacity: null` instead of fabricating `0`. Completed historical service days synced after completion retain finalized projections without turning `STALE`.
  - **Concurrency & Broker Resilience (`FR-055`, `NFR-013`, `NFR-014`, `NFR-016`, `NFR-022`):** `OccupancyEstimate` is locked (`SELECT ... FOR UPDATE`, savepoint-created if absent) before reading capacities or summing attributions; `OutboxPublisher` prioritizes unattempted rows and declares durable consumer bindings; `OccupancyEventConsumer` uses bounded TTL retry queues (`{queue}.retry.1..3`) and queue-specific DLQ routing keys (`occupancy-service.events.dlq`, `notification-service.events.dlq`).
- **Known Limitations & Deployment Status:**
  - `occupancy-service` is verified in CI against PostgreSQL 17 and RabbitMQ 4 service containers, and its container image is built in `build-images`, but `deploy/stack/dev.yml` deployment (`occupancy-db`, `occupancy-service`, `sync_trip_projections`, `consume_occupancy_events`) remains gated on provisioning external Swarm secrets on the dev VM (`OCC-08`).
  - Public passenger crowding endpoints (`FR-009`, `FR-053`) remain gated on `A-11` (`MET-164`, `OCC-07`).
