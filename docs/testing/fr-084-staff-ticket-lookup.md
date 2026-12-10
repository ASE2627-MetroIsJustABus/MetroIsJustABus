# FR-084: staff ticket lookup for support

FR-084 (Should) says: "Staff should be able to look up a ticket and its validation history for support purposes."

MET-69, 2026-12-09, base `5299882`. Tasks:
[`.ai/sdd/specs/staff-ticket-lookup/tasks.md`](../../.ai/sdd/specs/staff-ticket-lookup/tasks.md).

## Endpoints (ticketing-service, staff only)

| Method and path | Returns |
|---|---|
| `GET /api/ticketing/v1/staff/tickets/{ticketId}` | The ticket's state, journeys, validity window, state changes and validation counts |
| `GET /api/ticketing/v1/staff/tickets/{ticketId}/validations?limit=&cursor=` | The validation attempts, newest first, with the project's limit/cursor pagination (default 50, max 200) |

The history is a separate, paginated resource because a ticket can collect many attempts; an unlimited pass is one
example.

**Access:**
- `IsStaff`, the same permission as `staff/ticket-types` and `staff/usage/sales` (FR-101).
- A visitor gets `401`, a passenger gets `403` (even for their own ticket), and an unknown ticket gets
  `404 TICKET_NOT_FOUND`, all in the standard error shape (NFR-063).
- Both endpoints are read-only.

**Contract:** [`contracts/openapi/ticketing.v1.json`](../../contracts/openapi/ticketing.v1.json), regenerated with
`contracts/generate_openapi.py`. The change is additive only.

## Fields

| Field | Meaning | Source |
|---|---|---|
| `id`, `passengerId`, `purchaseId` | UUIDs only: no name, e-mail or payment data (FR-102, NFR-056) | `Ticket` |
| `ticketType` | `id`, `code`, `name` | `TicketType` |
| `status`, `terms` | The stored lifecycle state and the immutable purchase-time terms (FR-081) | `Ticket` |
| `journeys` | `permitted` (`terms.journeys`, null means unlimited), `used` (accepted validations), `remaining` | `compute_effective_remaining_journeys` |
| `validity` | `firstUseAt`; `periodEndsAt` (null without a period); `absoluteExpiry` (`terms.expires_at`); `expiredNow` (whether a validation now would be rejected as `EXPIRED`) | `build_validity_context`, `compute_effective_valid_until`, `is_ticket_expired` |
| `validations` | `total`, `accepted`, `rejected` | one aggregate query |
| `issuedAt`, `updatedAt` | Times | `Ticket` |
| `stateChanges[]` | `fromStatus`, `toStatus`, `reason`, `occurredAt`, oldest first | `TicketStateChange` |
| Attempts (`/validations`) | `attemptId`, `decidedAt`, `deviceTime`, `validatorId`, `stopId`, `result`, `reason` | `ValidationAttempt` |

The journeys and validity values come from the same functions the validation uses (`tickets/validity.py`), so the
lookup cannot disagree with what a validation would decide. `expiredNow` shows an expiry that has passed while the
stored status is still `ISSUED` or `ACTIVE`; nothing moves a ticket to `EXPIRED` on its own.

## Tests

[`tickets/tests/test_staff_ticket_lookup.py`](../../apps/ticketing-service/tickets/tests/test_staff_ticket_lookup.py),
`@pytest.mark.req("FR-084")`, on PostgreSQL. It runs in the `test-ticketing` CI job.

| Test | Checks |
|---|---|
| state, journeys, validity and state changes | A ticket with `{"journeys": 3, "expires_at": T0+1h}` has 2 accepted uses (T0, T0+10 min) and 2 rejected `EXPIRED` uses (T0+1 h, T0+1 h 1 s). The response gives `used` 2, `remaining` 1, counts 4/2/2, `expiredNow` true and `periodEndsAt` null, with state changes equal to the database rows. |
| period end | A 24-hour pass used at T0 gives `periodEndsAt` T0+24 h; the journeys are unlimited |
| history, newest first | Attempt ids, results and reasons equal the database rows in `-decided_at` order; `validatorId` and `stopId` are present |
| pagination | `limit=3` returns 3 attempts and a `next` cursor; both pages together hold 4 distinct attempts |
| visitor and passenger (both endpoints) | `401` and `403` with an error code; the passenger is the ticket's owner |
| unknown ticket (both endpoints) | `404 TICKET_NOT_FOUND`, with a `correlationId` |
| no personal data | No `@`, `email`, `fullName`, `phone` or payment-token key in either response |
| bounded queries | The same query count for a ticket with 1 attempt and one with 25: at most 6 for the detail, at most 3 for the history |

Result: **11 passed** on PostgreSQL 17 (local throw-away container). The NFR-050 endpoint inventory and the
`test_permissions.py` staff-route check also pass. The staff-route check lists every staff route explicitly, so the
two new routes were added to it.

## Limitations

- **API only:** `apps/web` has no staff area, so no web view was added.
- **Lookup by ticket id only:** there is no search by purchase id or passenger id yet.
- **Live data:** `expiredNow` uses the server clock at request time, so the same ticket can change from `false` to
  `true` without any write.
- **Schema setting:** `ENUM_NAME_OVERRIDES` gained an entry that keeps the ticket-status enum name
  (`TicketResponseStatusEnum`) when two serializers share it. This is a schema-generation setting; no API behaviour
  changed.
