# FR-048: validity rules per ticket type are data

FR-048 (Should) says: "Validity rules per ticket type shall be defined in data or configuration so new ticket types do
not require a redesign."

MET-40, 2026-12-09, base `f8cebb5`. No service code was changed.

## How rules are represented

| Where | What |
|---|---|
| `TicketType.terms` ([`ticket_types/models.py`](../../apps/ticketing-service/ticket_types/models.py)) | A JSON object holding the validity rules of a type. Staff create and edit it through `POST` and `PATCH /api/ticketing/v1/staff/ticket-types` (FR-080). |
| Validation of terms | `validate_ticket_type_terms` ([`ticket_types/services.py`](../../apps/ticketing-service/ticket_types/services.py)) checks the **values** of the known keys. An invalid value gives `422 INVALID_TICKET_TYPE_DATA`. |
| Snapshot at purchase (FR-081) | `create_purchase` copies the terms into `Purchase.terms_snapshot`. `finalize_approved` copies that into `Ticket.terms_snapshot`. `Ticket.save` sets `remaining_journeys` from `terms.journeys`. Later edits of the type do not reach issued tickets. |
| Evaluation | `evaluate_ticket_validity` ([`tickets/validity.py`](../../apps/ticketing-service/tickets/validity.py)) reads only the snapshot and the ticket state, at the server's decision time. Precedence: unknown, cancelled, expired, no journeys left, invalid context ([FR-041 rule table](../decisions/fr-041-ticket-validity-decision-table.md)). |
| Activation | On the first accepted use, `compute_activation_window` ([`tickets/services.py`](../../apps/ticketing-service/tickets/services.py)) sets `activated_at`, and `valid_until = min(first use + period_minutes, expires_at)`. |

Supported rule kinds. These are the only keys the evaluator reads:

| Key | Meaning | Rejection reason | Allowed values |
|---|---|---|---|
| `journeys` | Number of journeys; absent or `null` means unlimited | `NO_JOURNEYS_LEFT` | positive integer |
| `period_minutes` | Validity period that starts at the first accepted use | `EXPIRED` from `first use + period` (half-open) | positive integer |
| `expires_at` | Absolute end, whether or not the ticket was used | `EXPIRED` from `expires_at` (half-open) | ISO-8601 datetime, after `valid_from` |
| `valid_from` | Not valid before this time | `INVALID_CONTEXT` | ISO-8601 datetime |
| `allowed_stop_ids` | Valid only at these stops | `INVALID_CONTEXT` | non-empty list of non-blank strings |

Any combination of these needs no code; the two new types below prove it. These would still need code:
- a period measured in calendar days or service days rather than minutes;
- time-of-day or peak windows;
- per-day or per-period journey limits;
- zones, lines or transfers;
- rules that depend on the passenger.

## Tests

[`tickets/tests/test_fr048_configurable_validity.py`](../../apps/ticketing-service/tickets/tests/test_fr048_configurable_validity.py),
`@pytest.mark.req("FR-048")`, integration on PostgreSQL. It runs in the `test-ticketing` CI job, which uses
`-m "not system"`.
- Each type is created **only through the staff API**, and each ticket is bought through `create_purchase`, with
  a payment-client double that approves.
- Validations run through `accept_validation_request` with a fixed clock (`decided_at`).
- `T0` = 2026-12-14 08:00 UTC.

| Configuration (new type) | Use | Time | Expected | Actual |
|---|---|---|---|---|
| `TRIPLE_90` `{"journeys": 3, "period_minutes": 90}` | 1st | T0 | ACCEPTED, ACTIVE, 2 left, `valid_until` T0+90 min | as expected |
| same ticket | 2nd | T0+30 min | ACCEPTED | ACCEPTED |
| same ticket | 3rd | T0+89 min 59 s | ACCEPTED, USED_UP, 0 left | as expected |
| same ticket | 4th | T0+89 min 59 s | REJECTED NO_JOURNEYS_LEFT | as expected |
| `TRIPLE_90_B`, same terms | 1st, 2nd | T0, T0+89 min 59 s | ACCEPTED, ACCEPTED | as expected |
| same ticket (1 journey left) | 3rd | T0+90 min (exact boundary) | REJECTED EXPIRED (expiry has precedence) | as expected |
| same ticket | 4th | T0+90 min 1 s | REJECTED EXPIRED; 1 journey still recorded | as expected |
| `DAY_UNLIMITED` `{"period_minutes": 1440, "expires_at": T0+6 h}` | 4 uses | T0, +10 min, +1 h, +3 h | ACCEPTED, unlimited, `valid_until` = T0+6 h (min of day and absolute expiry) | as expected |
| same ticket | next | T0+6 h − 1 s | ACCEPTED | ACCEPTED |
| same ticket | next | T0+6 h (exact absolute expiry) | REJECTED EXPIRED | as expected |
| same ticket | next | T0+6 h + 1 s | REJECTED EXPIRED | as expected |
| `DAY_UNLIMITED_B`, same terms, never used | 1st | T0+6 h | REJECTED EXPIRED; ticket stays ISSUED | as expected |
| `TRIPLE_90_C`: ticket bought, then staff edit to `{"journeys": 1, "period_minutes": 10}` | old ticket ×3 | T0, +20, +40 min | ACCEPTED ×3 (snapshot unchanged) | as expected |
| ticket bought after the edit | 1st, 2nd | T0, T0+5 min | ACCEPTED, then REJECTED NO_JOURNEYS_LEFT | as expected |
| Staff create with `journeys: 0`, `period_minutes: -90`, `journeys: "three"`, `expires_at: "not-a-date"`, `expires_at` before `valid_from` | — | — | 422 INVALID_TICKET_TYPE_DATA | 422 ×5 |

Result: **10 passed** on PostgreSQL 17 (local throw-away container, 2026-12-09).

## Gap found (not fixed; no service code may change in MET-40)

**Unknown terms keys are accepted and silently ignored.**
- `validate_ticket_type_terms` checks the values of the five known keys, but does not reject other keys.
- A probe, which was run and then removed and is not committed, created a type with
  `{"journey": 3, "max_rides_per_day": 2}`, a typo for `journeys` plus an unsupported rule. The API answered **201**
  and stored the terms as given.
- The ticket bought from it had `remaining_journeys = null`, and **5 of 5 uses were ACCEPTED**: the intended
  3-journey ticket was unlimited.
- A fix would be to reject keys outside the supported set with 422. That is a service-code change for a separate
  task.

## Limitations

- **Every ticket is bought the same way:** through `create_purchase` with a payment double. The payment step itself
  is covered by the purchase tests.
- **Decision time:** validation time is the server time (`decided_at`, D-02), set by a fixed clock. The device time
  (`usedAt`) does not affect validity.
- **Stop-based rules:** `valid_from` and `allowed_stop_ids` are covered by the existing validation tests, not by new
  types here.
- **Stored status:** a rejected use never changes the ticket's stored status. An expired ticket stays `ISSUED` or
  `ACTIVE` (see the behaviour models, ticket state).
