# Requirements — E2E-08 staff edits, preserved issued data and operational history (`MET-185`)

**Status:** proposed with MET-185. Approval happens in `tasks.md` before any test or code.
**Source:** Linear MET-185 (original brief v1.0, pp. 3, 5 and 7–10: acceptance/system testing, component interactions
and failures). E2E-08 is an integrated acceptance scenario, not a new FR/NFR. Related keys: FR-076, FR-083, FR-084,
FR-094, FR-104.
**Decisions used:** [A-09 history retention](../../steering/decisions/A-09-history-retention.md) (closed operational
history is kept 12 months after closure), [A-07 staff roles](../../steering/decisions/A-07-staff-roles.md) (a single
operational staff role).

## 1. Purpose

Exercise staff maintenance against entities passengers already use and tickets already issued, through the real staff
workflows (the staff HTTP APIs with real authentication), not isolated CRUD calls. Every staff feature it touches exists
on `main`. E2E-08 adds scenario tests and evidence; it changes no product code, schema or contract.

## 2. Acceptance checks

Each Linear acceptance criterion is split into checks that can be verified one by one.

| ID | Check | Linear AC | Req |
|---|---|---|---|
| E8-01 | Staff create stops, a line with an ordered pattern, a schedule with a variant and a trip, and publish it. Public consultation (lines, line stops, line schedule, stop departures) shows them | AC1 | FR-070 to FR-073, FR-001 to FR-005 (context) |
| E8-02 | Inconsistent edits are rejected with an `error.code` and leave no state or audit record: unknown or inactive stop in a pattern (`INVALID_STOP_REFERENCE`), stop times out of order (`INVALID_STOP_TIME_ORDER`) | AC1 | FR-074 |
| E8-03 | References in use: deactivating a stop and replacing the line pattern that a published trip uses keep that trip and its stop times readable. An in-place edit of the published trip is refused (`SCHEDULE_NOT_EDITABLE`). A revision that still references the retired pattern cannot be published (`INACTIVE_NETWORK_REFERENCE`). Once corrected, it supersedes the old revision | AC1 | FR-075, FR-072, FR-073 |
| E8-04 | A passenger buys type T. Staff change T's name, price and terms. The issued ticket keeps the agreed price and terms in the passenger view and the staff lookup. Buying at the old price is refused (`PRICE_CHANGED`) and charges nothing. Buying at the new price issues a ticket on the new terms | AC2 | FR-080, FR-081, FR-075, FR-084 |
| E8-05 | Retiring T removes it from sale (`TICKET_TYPE_NOT_AVAILABLE`, not listed). The retired type and both tickets stay readable with their own terms | AC2 | FR-080, FR-103 |
| E8-06 | Staff register a disruption on the used line, edit it, extend it and close it. The passenger disruption feed and the trip's status and delay follow each step, and the trip is restored after closure | AC3 | FR-010, FR-092, FR-093 |
| E8-07 | Each step leaves one outbox event (`DisruptionCreated`, `DisruptionUpdated` ×2, `DisruptionClosed`) with versions 1 to 4 and the line in scope. These are the events notification-service consumes | AC3 | FR-064, FR-069 |
| E8-08 | Notification side: those events produce the update and closure inbox entries for subscribed passengers. Covered by the existing E2E-05 test, linked from the evidence | AC3 | FR-063 to FR-068 (E2E-05) |
| E8-09 | The disruption history lists every change with its actor, correlation id and UTC time, in order. The staff audit (core and ticketing) records the network, schedule and ticket-type edits with the acting staff member | AC3 | FR-095, NFR-057 |
| E8-10 | Reconciliation: after all edits, the superseded schedule with its trip and stop times, the closed disruption, the retired ticket type and the old tickets remain readable through staff APIs. The evidence records the A-09 retention decision | AC4 | FR-103, A-09 |

## 3. Out of scope

- A cross-service full-stack run (browser or Compose). It belongs to MET-131 (NFR-082, automate system and end-to-end
  scenarios). Each check runs inside the service that owns the data.
- FR-076 future-dated schedule changes: MET-64 is in Backlog. Recorded as *Pending*.
- FR-104 extended historical queries. The issue marks them optional (Should scope).
- FR-083 aggregated boarding and ticket-sales indicators: a related planning key with no MET-185 acceptance
  criterion. Covered by its own tests (MET-68).
- FR-094 planned disruptions with a future start: the E2E-08 disruption is already active. Covered by its own tests
  (MET-74).
- Automated expiry at the A-09 12-month cutoff and backup retention (follow-up work under A-09).

## 4. Non-functional constraints

- Throw-away users and in-memory test keys only; no secrets in code or evidence (NFR-056).
- Payment-sim is replaced by the same approving stub as the FR-081 purchase tests; no real payment (A-04).
- The disruption window is anchored to today in the operating timezone, so the test does not depend on the time of day.

## 5. Open questions

None. If a check fails, report it as a product defect. Do not weaken the check.
