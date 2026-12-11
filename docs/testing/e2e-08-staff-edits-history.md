# E2E-08: Staff Edits, Preserved Issued Data and Operational History

- **Scenario ID:** E2E-08
- **Linear Issue:** [MET-185](https://linear.app/metroisjustabus-ase/issue/MET-185)
- **Spec:** [`.ai/sdd/specs/e2e-staff-edits-history/`](../../.ai/sdd/specs/e2e-staff-edits-history/requirements.md)
- **Component Scope:** `apps/core-backend`, `apps/ticketing-service` (and `apps/notification-service` through E2E-05)
- **Related Requirements & Baseline Keys:** FR-010, FR-064, FR-069, FR-070 to FR-075, FR-080, FR-081, FR-084,
  FR-092, FR-093, FR-095, FR-103, NFR-057; other planning keys FR-076, FR-083, FR-094, FR-104
- **Decision used:** [A-09 history retention](../../.ai/steering/decisions/A-09-history-retention.md)

---

## 1. Purpose and Scope

E2E-08 exercises staff maintenance against data passengers already use: a published timetable with a running trip,
issued tickets and an active disruption. Each step goes through the real staff and passenger HTTP APIs, with real
authentication, in the service that owns the data. The tests cross views, permissions, services, audit, outbox and the
database in one journey per service. They do not test isolated CRUD calls.

This is **not a cross-service full-stack run**. The consumer side of the disruption events is the existing E2E-05
test. A browser or Compose run across services belongs to MET-131 (NFR-082).

## 2. Verification Matrix

| Check | What is verified | Result | Evidence |
| :--- | :--- | :--- | :--- |
| E8-01 | Staff create stops, a line with an ordered pattern, a schedule, a variant and a trip, and publish them. Public lines, line stops, schedule and departures show them | Pass | core test (1) |
| E8-02 | Unknown or inactive pattern stop is rejected with `INVALID_STOP_REFERENCE`, stop times out of order with `INVALID_STOP_TIME_ORDER`. No pattern, trip or audit record is left | Pass | core test (1) |
| E8-03 | Deactivating a used stop and replacing the used pattern keep the published trip readable with its stops. An in-place trip edit gets `SCHEDULE_NOT_EDITABLE`. A revision on the retired pattern gets `INACTIVE_NETWORK_REFERENCE`. After correction it supersedes the old revision | Pass | core test (1) |
| E8-04 | After a price and terms change, the issued ticket keeps 750 EUR and 5 journeys / 120 min for the passenger and in the staff lookup. A purchase at the old price gets `PRICE_CHANGED` with no charge. A new purchase is issued at 900 with the new terms | Pass | ticketing test (2) |
| E8-05 | A retired type is no longer offered (`TICKET_TYPE_NOT_AVAILABLE`). The type and both tickets stay readable with their own terms | Pass | ticketing test (2) |
| E8-06 | A disruption is registered, edited, extended and closed by two staff members. The passenger feed and the trip's status and delay follow each step, and the trip is `ON_TIME` again after closure | Pass | core test (1) |
| E8-07 | The outbox holds `DisruptionCreated`, `DisruptionUpdated` ×2 and `DisruptionClosed`, versions 1 to 4, with the line in scope | Pass | core test (1) |
| E8-08 | Those events produce update and closure inbox entries for subscribed passengers | Pass (existing) | E2E-05 test (3) |
| E8-09 | The disruption history shows actor, correlation id and ascending UTC time for each change. The staff audit records the line, stop, schedule and ticket-type edits with the acting staff member | Pass | core (1) and ticketing (2) tests |
| E8-10 | The superseded schedule with its trip and stop times, the closed disruption, the retired type and the old tickets are still readable through staff APIs after all edits | Pass | core (1) and ticketing (2) tests |
| FR-076 | Schedule changes that take effect in the future | Pending | MET-64 is in Backlog |
| FR-104 | Extended historical queries | Not in scope | Optional (Should) in MET-185 |
| FR-083 | Aggregated boarding and ticket-sales indicators | Not in scope | No MET-185 criterion; own tests (MET-68) |
| FR-094 | Planned disruptions with a future start | Not in scope | Disruption here is already active; own tests (MET-74) |

Tests:

1. [`apps/core-backend/common/tests/test_e2e08_staff_edits_history.py`](../../apps/core-backend/common/tests/test_e2e08_staff_edits_history.py)
2. [`apps/ticketing-service/tickets/tests/test_e2e08_ticket_type_edits.py`](../../apps/ticketing-service/tickets/tests/test_e2e08_ticket_type_edits.py)
   (marked `integration`, runs on PostgreSQL 17)
3. [`apps/notification-service/notifications/tests/test_e2e_subscriptions_disruptions.py`](../../apps/notification-service/notifications/tests/test_e2e_subscriptions_disruptions.py)
   ([E2E-05 evidence](e2e-05-subscriptions-disruptions-notifications.md))

All carry `@pytest.mark.req("E2E-08", ...)` with the requirement IDs above, except the reused E2E-05 test.

## 3. History Retention (A-09)

A-09 keeps closed operational history for **12 months after closure** and backup copies for 30 days. E2E-08 checks
that history is retained after every staff edit in this journey: superseded schedules, closed disruptions, retired
ticket types and issued tickets all remain queryable. Automated expiry at the 12-month cutoff is not implemented yet.
It is A-09 follow-up work, so this scenario does not test the cutoff.

## 4. Run

Run locally on 2026-12-10 on branch `MET-185-e2e08-staff-edits-history` (base `main` at `f4ae595`), not in CI:

- `bash scripts/ci-check.sh`: every gate that ran passed. These were ruff, the static-analysis self-test, contracts,
  the pipeline and architecture guards, commit trailers, bandit and Trivy, and core-backend tests (329 passed) and
  integration. Also ticketing-service `makemigrations --check`, tests (360 passed, 1 skipped) and integration with no
  skips (185 passed), on throw-away PostgreSQL 17 and RabbitMQ 4 containers. Gitleaks was not installed on this
  machine and was **skipped**, so CI runs it.
- `scripts.testing.check_verification_policy --check`: passed.
- First run: the ticketing test failed because it expected raw `terms` in the public catalogue, which exposes only
  name, description, price and currency. The test now checks name and price there and the terms on the issued ticket.
  No product change.

## 5. Follow-ups

- Cross-service full-stack E2E-08 journey (staff browser or API across core, ticketing and notifications): MET-131.
- FR-076 future-dated schedule changes (MET-64) once implemented.
- The public ticket catalogue shows name, description, price and currency, not raw terms. Passengers see the new terms
  only on the issued ticket.
