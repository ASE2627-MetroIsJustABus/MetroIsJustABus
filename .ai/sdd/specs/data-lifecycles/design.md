# FR-105 design — stable versus operational data

Builds on [DES-01 section 6](../domain-data-ownership/design.md#6-event-records-and-stable-versus-operational-data)
and the NFR-032 map [entity-ownership.json](../../../../docs/architecture/entity-ownership.json). No new entities,
migrations or endpoints: the existing implementation already separates the two lifecycles, and this design makes
the separation explicit and checked.

## Classification

[docs/architecture/data-lifecycles.json](../../../../docs/architecture/data-lifecycles.json) gives every entity of
the ownership map exactly one lifecycle:

| Lifecycle | Meaning | Entities |
|---|---|---|
| stable | Reference definitions changed rarely by staff; deactivated or revised, never deleted (principle 7) | Line, Stop, RoutePattern, PatternStop, Schedule, ScheduleVariant, Holiday, ScheduledTrip, StopTime, TicketType, Validator, TripCapacity, VehicleTypeCapacity, User, AccountProfile, RoleAssignment |
| operational | Fast-changing state and its history | TripOccurrence, TripOperationalState, Disruption(+Scope, +Change), Purchase, Ticket, TicketStateChange, ValidationAttempt, Subscription(+Revision), NotificationPreference(+Revision), Notification, DeliveryAttempt, occupancy observations/estimates/weights, StaffAudit records, AuthSession, SimulatedPayment |

FR-105's "trips" are the dated, changing trip state (TripOccurrence / TripOperationalState, derived from
disruptions). ScheduledTrip and StopTime are the published timetable *baseline* and are stable, revised through
schedule revisions (A-01, A-02: disruptions are overlays, not timetable rewrites). **Needs team confirmation.**

## Rules and where they are enforced

| Rule | Enforcement |
|---|---|
| R1 Every owned entity has one lifecycle; Line/Stop stable; trip state, disruptions, tickets, validations, subscriptions, notifications operational | `tests/architecture/test_fr105_data_lifecycles.py` (map coverage) |
| R2 A stable model never references an operational model | same file (AST over every `models.py`) |
| R3 Every relational field to a stable model is `on_delete=PROTECT`: stable rows referenced by history cannot be hard-deleted, and history is never cascaded away | same file; behaviourally in core |
| R4 Separate write paths: stable apps' `services.py` never import operational write services/pure-operational models; operational apps' `services.py` read pure-stable apps only via `models`/`selectors` | same file (AST over every `services.py`; mixed apps are not importers under R4) |
| R5 Interfaces: stable data is written under `/staff/lines`, `/staff/stops`, `/staff/schedules`, operational under `/staff/disruptions`; operational changes publish only `core.disruption.*`/`core.trip.*` events, stable changes `core.network.changed`/`core.schedule.changed` | `apps/core-backend/common/tests/test_fr105_lifecycle_separation.py` (event check); URL modules per app |
| R6 Routine operational changes (register, update, extend, close disruption) leave every stable row byte-identical, including `version`/`updated_at`, and append history | same core test file |
| R7 Disruption effects are a read-time overlay: expected times change, planned `StopTime` rows do not | same core test file; FR-013 tests |
| R8 Deactivating stable data keeps operational history and its references intact | same core test file |

Ticketing (issued terms immutable when a TicketType changes) is already covered by the FR-081/FR-103 tests in
`apps/ticketing-service` (`tickets/tests/test_preserved_terms.py`, `ticket_types/tests/test_staff_ticket_types.py`).
Notification and occupancy hold stable data only as UUIDs or event-fed projections (NFR-004/NFR-032 guards).

## FR-103 retention (MET-80)

Retention is enforced by not deleting: principle 7 and the no-hard-delete convention already apply. This design
records the retained set, guards it, and closes the one place where history was overwritten. No expiry runs. A-09's
12-month window is the minimum kept, and disposal is follow-up work.

| FR-103 term | Entities (ownership map) | Closure that starts the A-09 clock | Retained by |
|---|---|---|---|
| schedules | Schedule, ScheduleVariant, ScheduledTrip, StopTime | schedule retired/superseded (`status`, `updated_at`) | soft retire; published rows immutable; FR-105 R3 PROTECT |
| trips | ScheduledTrip, StopTime; TripOperationalState (derived, not stored) | schedule retired; disruption closed | baseline as above; operational state rebuilt from retained disruptions |
| disruptions | Disruption, DisruptionScope, DisruptionChange | `status=CLOSED`, `effective_to` | append-only `DisruptionChange` (snapshot includes scope) |
| tickets | Purchase, Ticket, TicketStateChange | ticket expired/used up (`TicketStateChange`) | no delete paths; frozen terms (FR-081); append-only state changes |
| validations | ValidationAttempt | attempt time | append-only |
| subscriptions | Subscription, SubscriptionRevision (`subscriptions.SubscriptionHistory`) | period end `valid_to` | soft cancel; history row per period (new) |
| notifications | Notification (`NotificationRecord`, `InboxNotification`) | creation/delivery | no delete paths |

**Hard-delete allowlist** (in `data-lifecycles.json`, guard fails on anything else):
- `DisruptionScope` in `disruptions/services.py`: current-scope index rows are replaced on a scope edit. Every
  version of the scope is kept in the append-only `DisruptionChange.snapshot.scope`.
- `StopTime` in `schedules/services.py`: replaced only while the schedule is a draft (`ScheduleNotEditableError`
  otherwise), so published stop times are never deleted.

**Guard** `tests/architecture/test_fr103_history_retention.py` (AST, no Django): every FR-103 entity is in the
lifecycle and ownership maps, maps to a concrete model or is declared derived; no `<Model>.objects…delete()` on a
retained model outside the allowlist in any non-test, non-migration module; no `on_delete=CASCADE` towards a retained
model. Negative controls cover each rule. Instance-level `obj.delete()` is not resolved by type (none exist today);
review covers it.

**`SubscriptionHistory`** (notification-service, mirrors `PreferenceHistory`), table `subscription_history`:
`subscription` FK PROTECT, `passenger_id`, `entity_type`, `entity_id`, `valid_from`, `valid_to` (null = open).
Constraints: `uq_subscription_history_open` (one open row per subscription, partial on `valid_to IS NULL`),
`ck_subscription_history_period` (`valid_to >= valid_from`). Written in the same transaction as the subscription
row: create/re-activate opens a period, cancel closes the open one. The subscription row is locked with
`select_for_update` so concurrent cancels cannot close twice. Migration `0003` adds the table and backfills one period
per existing subscription (`created_at` → `cancelled_at`). Its reverse removes nothing it did not add.
