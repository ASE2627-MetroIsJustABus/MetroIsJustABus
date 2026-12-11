# Design — E2E-08 staff edits, preserved issued data and operational history (`MET-185`)

See [requirements.md](requirements.md) for the checks E8-01 to E8-10.

## 1. Overview

Like E2E-05 and E2E-07, E2E-08 runs as API-level scenario tests in the service that owns each part of the data. Each
test drives the real staff and passenger HTTP endpoints through DRF's `APIClient` with real authentication, so the
checks cross views, permissions, services, audit, outbox and the database in one journey. The tests run under each
service's normal CI test command. No product code, schema, migration or contract changes.

| Part | Test | Checks |
|---|---|---|
| core-backend | `apps/core-backend/common/tests/test_e2e08_staff_edits_history.py` | E8-01, 02, 03, 06, 07, 09 (core), 10 (core) |
| ticketing-service | `apps/ticketing-service/tickets/tests/test_e2e08_ticket_type_edits.py` | E8-04, 05, 09 (ticketing), 10 (ticketing) |
| notification-service | existing `notifications/tests/test_e2e_subscriptions_disruptions.py` (E2E-05) | E8-08 |

## 2. core-backend journey

Two staff users (A and B) sign in through `/auth/login`, so the history can show two different actors.

1. **Network (E8-01, E8-02):** create four stops and deactivate one. Create a line. `PUT /staff/lines/{id}/patterns`
   with an unknown stop and then with the inactive stop. Both get 400 `INVALID_STOP_REFERENCE`, and neither leaves a
   pattern or an audit record. Then set the valid pattern A→B→C.
2. **Timetable (E8-01, E8-02):** create a schedule with a daily variant valid around today. A trip with stop times out
   of order gets 422 `INVALID_STOP_TIME_ORDER` and creates no trip. A valid trip at 12:00 is created and the schedule
   is published. The public lines, line stops, line schedule and stop departures show it, `ON_TIME`.
3. **References in use (E8-03):** deactivate stop C and replace the pattern with A→B. The public schedule still
   serves the same trip with stops A, B, C. `PATCH` on the published trip returns 409 `SCHEDULE_NOT_EDITABLE`. `revise`
   creates a draft. Publishing it with `supersedeExisting` returns 422 `INACTIVE_NETWORK_REFERENCE` (retired pattern),
   until its trip is moved to the new pattern. It then publishes, and the public schedule serves the new trip.
4. **Disruption (E8-06):** A registers a `DELAY` of 10 minutes on the line from local midnight for 26 h. B edits it to
   25 minutes and A extends it. B closes it. After each step, `/disruptions`, `/disruptions/{id}` and the trip's
   `operationalStatus`/`delayMinutes` in the line schedule match.
5. **Events (E8-07):** the `Disruption*` outbox rows, parsed with `metro_common.events.DisruptionEventV1`, are
   Created, Updated, Updated, Closed with versions 1 to 4 and the line in `line_ids`.
6. **History and audit (E8-09):** `/staff/disruptions/{id}/history` returns REGISTERED, UPDATED, UPDATED, CLOSED, with
   actors A, B, A, B, the request correlation ids, and ascending UTC times. `/staff/audit` filtered by entity shows
   `line.created` + 2× `line.pattern_set`, `stop.created` + `stop.deactivated`, and `schedule.created` +
   `schedule.published`, all by A with role `staff`.
7. **Retained history (E8-10):** the old schedule is `RETIRED` with `retiredAt`. Its trip still has offsets 0/10/20.
   The disruption is `CLOSED` with `closedAt`.

## 3. ticketing-service journey

Staff and passenger clients come from the existing `api_client_for` fixture (RS256 test key). Payment-sim is replaced
by the approving `PaymentClient` mock that the FR-081 tests use.

1. Staff create type T (750 EUR, 5 journeys / 120 min). The passenger buys it.
2. Staff `PATCH` T: new name, 900, 2 journeys / 60 min. `GET /tickets/{id}` and `GET /staff/tickets/{id}` still show
   750 and the original terms (E8-04).
3. A purchase at 750 is refused with 422 `PRICE_CHANGED` and does not call the payment client. The catalogue shows the
   new name and 900 (it does not expose raw terms). A purchase at 900 issues a ticket on the new terms. The first ticket is unchanged (E8-04).
4. Staff retire T. It leaves the catalogue, and a purchase gets 422 `TICKET_TYPE_NOT_AVAILABLE`. The staff detail shows
   it `RETIRED` with its last terms. The passenger still lists both tickets, and the old one keeps its terms (E8-05,
   E8-10).
5. `/staff/audit` for T lists `ticket_type.created`, `updated` and `retired`, all with the staff actor (E8-09).

## 4. Risks and alternatives

- **Not a full-stack run.** These checks do not cross service boundaries over the network. The consumer side of the
  disruption events is covered by E2E-05, and the full-stack journey is MET-131's scope. The evidence states this.
- **Time of day.** The disruption starts at local midnight and lasts 26 h. The trip runs at 12:00 on a timetable valid
  from yesterday to +30 days, so the result does not depend on when the test runs (the same approach as FR-093).
