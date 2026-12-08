# NFR-032 — Single owning component per entity (MET-106)

Linear: [MET-106](https://linear.app/metroisjustabus-ase/issue/MET-106). NFR-032: every entity has a single owning
component that is the source of truth. Map: [domain-data-ownership/design.md](../../.ai/sdd/specs/domain-data-ownership/design.md)
(principle 4 in [principles.md](../../.ai/steering/principles.md)). Machine-readable copy, checked against both the
design table and the code: [docs/architecture/entity-ownership.json](../architecture/entity-ownership.json).
Branch `MET-106-entity-ownership`, base `origin/main` `f5ea14b`, 2026-12-08.

## Ownership

| Entity | Owner | Storage | Write interface | Projections elsewhere |
|---|---|---|---|---|
| User, AccountProfile, RoleAssignment, AuthSession* | core-backend | core DB | `/api/core/v1/auth/*`; staff provisioned server-side | UUIDs in JWT `sub` |
| Line, Stop, RoutePattern, PatternStop | core-backend | core DB | `/api/core/v1/staff/lines`, `/staff/stops` | — |
| Schedule, ScheduleVariant, ScheduledTrip, StopTime, Holiday* | core-backend | core DB | `/api/core/v1/staff/schedules`, `/staff/holidays` | occupancy `TripScheduleProjection` (ScheduledTrip), `TripStopProjection` (StopTime), fed by core events |
| Disruption, DisruptionScope, DisruptionChange | core-backend | core DB | `/api/core/v1/staff/disruptions`; events `core.*` | notifications built from events |
| TicketType, Purchase, Ticket, TicketStateChange, Validator, ValidationAttempt | ticketing-service | ticketing DB | `/api/ticketing/v1/staff/ticket-types`, `/purchases`, `/validations` | `TicketPurchased` event to notification |
| BoardingObservation, BoardingAttribution, TripCapacity, OccupancyEstimate, VehicleTypeCapacity*, HistoricalDemandWeight*, occupancy StaffAudit* | occupancy-service | occupancy DB | `TicketValidated` events; `/api/occupancy/v1/staff/trips/{id}/capacity`, `/staff/vehicle-types` | — |
| Subscription, NotificationPreference, PreferenceRevision (`PreferenceHistory`), Notification (`NotificationRecord` + `InboxNotification`) | notification-service | notification DB | `/api/notifications/v1/subscriptions`, `/preferences`; change events | — |
| SimulatedPayment (`Payment`) | payment-sim | SQLite file | `/api/payment-sim/v1/payments` | payment reference on Purchase |
| OutboxEvent / InboxEvent | each publisher or consumer | its own DB | its own relay or consumer | — (no shared event tables) |

\* In the code but not in the design table (see Mismatches).

In the design table but not stored as their own model: TripOccurrence, TripOperationalState, core StaffAudit,
ticketing StaffAudit, HistoricalCrowding, SubscriptionRevision, DeliveryAttempt.

## Mismatches found (reported, code unchanged)

The map is not redesigned here. The JSON records these as `in_design: false`; the team should add them to
design.md or confirm otherwise.

| In code | Component | Note |
|---|---|---|
| `AuthSession` | core-backend | Login sessions; core-owned identity data not named in the table |
| `Holiday` | core-backend | Calendar data for schedule variants (A-01) |
| `VehicleTypeCapacity` | occupancy-service | The design says no vehicle entity "unless the team chooses vehicle-type defaults"; the code has them |
| `HistoricalDemandWeight` | occupancy-service | Attribution weights (A-03); the design names `HistoricalCrowding`, which is not implemented |
| `StaffAuditLog` | occupancy-service | Occupancy's own staff audit; the table lists audit only for core and ticketing |

Naming differences, mapped in the JSON:
- `Payment` = SimulatedPayment;
- `PreferenceHistory` = PreferenceRevision;
- `NotificationRecord` + `InboxNotification` = Notification.

No entity is defined in two components, no service imports another service's packages, and no database is shared:
there were no competing authoritative copies to fix.

## Test

`tests/architecture/test_nfr032_entity_ownership.py`, all tests `@pytest.mark.req("NFR-032")`. Plain pytest: the
code is read with `ast`, deployment files with PyYAML, no Django setup.

| Test | Checks |
|---|---|
| `test_every_model_maps_to_exactly_one_entry_of_its_own_component` | Every concrete Django model in `apps/*` and `simulators/payment-sim` is listed once in the JSON, under its own component; no stale entries |
| `test_no_business_entity_is_defined_in_two_components` | No model class defined as a source of truth in two components; only the declared per-component outbox/inbox tables may repeat |
| `test_projections_belong_to_another_owner_and_are_not_written_through_an_api` | Each projection names an entity of another owner and is not referenced by the component's API code (event-fed only) |
| `test_json_map_agrees_with_the_design_ownership_table` | Every entity in the design table is in the JSON with the same owner, and vice versa |
| `test_each_service_has_its_own_database` | `DATABASES` name comes from the service's own setting; default database names differ; in `deploy/stack/dev.yml` and the MET-83 Compose file each database host serves one component |
| `test_no_service_imports_another_services_packages` | No module imports a top-level package that exists only in another service |

Run from the repository root:

```bash
uv run --with pytest --with pyyaml pytest tests/architecture -q
```

**Result:** 6 passed.

**Planted violation:** a `Ticket` model added to notification-service's `subscriptions/models.py`, plus a notification
module importing `purchases.models`, gave 3 failures:
- `subscriptions.Ticket is not in the ownership map`;
- `same model class ... {'Ticket': ['notification-service', 'ticketing-service']}`;
- `... imports purchases.models from another service`.

After removing both: 6 passed.

## Limitations

- **Not in CI yet.** No existing CI job runs repository-level pytest, and adding a job was out of scope for a trivial
  wiring. Run the command above locally, or add a job later.
- **Only Django models are checked.** Ownership of data in events and caches (web, simulators) is not.
- **Projections:** "not written through an API" is checked by name in the component's `api` package; a projection
  written indirectly through a service function called from an API view would not be caught.
- **Deployment coverage:** occupancy-service is not in `deploy/stack/dev.yml` or the MET-83 Compose file yet, so
  only its settings default is checked.
