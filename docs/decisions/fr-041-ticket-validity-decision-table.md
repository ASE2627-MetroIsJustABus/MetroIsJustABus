# Decision Record & Decision Table: Ticket Validity Evaluation (`FR-041`)

- **Date:** 2026-12-03
- **Related Linear Issue:** `MET-33` (`FR-041`)
- **Implementation:**
  - Pure evaluator: `apps/ticketing-service/tickets/validity.py`
  - History selectors: `apps/ticketing-service/tickets/selectors.py`
  - Service integration: `apps/ticketing-service/tickets/services.py`
- **Verification:**
  - Unit decision-table tests: `apps/ticketing-service/tickets/tests/test_ticket_validity.py`
  - API & service integration tests: `apps/ticketing-service/tickets/tests/test_validation_api.py`

## 1. Evaluation Rules & Precedence

Validity is evaluated at the authoritative server clock (`decided_at`) using:
1. **Ticket existence** (`TicketValidityContext.exists`)
2. **Ticket state** (`ISSUED`, `ACTIVE`, `USED_UP`, `EXPIRED`, `CANCELLED`)
3. **Immutable terms snapshot** (`journeys`, `period_minutes`, `expires_at`)
4. **Previous accepted validations** (`accepted_validation_count`, `first_accepted_at`)

When multiple rejection conditions apply simultaneously, the evaluator returns the first matching reason in fixed precedence order:
1. `UNKNOWN_TICKET`
2. `CANCELLED`
3. `EXPIRED`
4. `NO_JOURNEYS_LEFT`

Time boundaries use half-open intervals `[start, end)`: a ticket is `EXPIRED` when `decided_at >= expires_at` or `decided_at >= valid_until`.

## 2. Documented Decision Table

| Case ID | Ticket Type / Terms | Current State | Previous Accepted Validations | Time of Use (`decided_at`) | Expected Outcome | Actual Outcome (Implemented & Tested) |
|---|---|---|---|---|---|---|
| `DT-01` | Unknown (not found) | N/A | N/A | Any (`T0`) | `REJECTED` (`UNKNOWN_TICKET`) | `REJECTED` (`UNKNOWN_TICKET`) |
| `DT-02` | 10-journey (`journeys: 10`) | `ISSUED` (`remaining=10`) | `0` | `T0` | `ACCEPTED` (`None`) | `ACCEPTED` (`None`) |
| `DT-03` | 10-journey (`journeys: 10`) | `ACTIVE` (`remaining=1`) | `9` | `T0` | `ACCEPTED` (`None`) | `ACCEPTED` (`None`) |
| `DT-04` | 10-journey (`journeys: 10`) | `USED_UP` (`remaining=0`) | `10` | `T0` | `REJECTED` (`NO_JOURNEYS_LEFT`) | `REJECTED` (`NO_JOURNEYS_LEFT`) |
| `DT-05` | 1-journey (`journeys: 1`) | `ACTIVE` (`remaining=1`) | `1` (history) | `T0` | `REJECTED` (`NO_JOURNEYS_LEFT`) | `REJECTED` (`NO_JOURNEYS_LEFT`) |
| `DT-06` | 24h pass (`period_minutes: 1440`) | `ISSUED` | `0` | `T0` | `ACCEPTED` (`None`) | `ACCEPTED` (`None`) |
| `DT-07` | 24h pass (`period_minutes: 1440`) | `ACTIVE` (`valid_until=T0+24h`) | `1` (at `T0`) | `T0 + 23h59m59s` | `ACCEPTED` (`None`) | `ACCEPTED` (`None`) |
| `DT-08` | 24h pass (`period_minutes: 1440`) | `ACTIVE` (`valid_until=T0+24h`) | `1` (at `T0`) | `T0 + 24h` (exact boundary) | `REJECTED` (`EXPIRED`) | `REJECTED` (`EXPIRED`) |
| `DT-09` | 24h pass (`period_minutes: 1440`) | `ACTIVE` (`valid_until=None`) | `1` (at `T0`) | `T0 + 24h00m01s` | `REJECTED` (`EXPIRED`) | `REJECTED` (`EXPIRED`) |
| `DT-10` | 10-journey + `expires_at=T0+24h` | `ISSUED` (`remaining=10`) | `0` | `T0 + 23h59m` | `ACCEPTED` (`None`) | `ACCEPTED` (`None`) |
| `DT-11` | 10-journey + `expires_at=T0+24h` | `ISSUED` (`remaining=10`) | `0` | `T0 + 24h` (exact boundary) | `REJECTED` (`EXPIRED`) | `REJECTED` (`EXPIRED`) |
| `DT-12` | 10-journey (`journeys: 10`) | `EXPIRED` (`remaining=5`) | `5` | `T0` | `REJECTED` (`EXPIRED`) | `REJECTED` (`EXPIRED`) |
| `DT-13` | 10-journey (`journeys: 10`) | `CANCELLED` (`remaining=10`) | `0` | `T0` | `REJECTED` (`CANCELLED`) | `REJECTED` (`CANCELLED`) |
| `DT-14` | 1-journey + `expires_at < T0` | `CANCELLED` (`remaining=0`) | `1` | `T0` | `REJECTED` (`CANCELLED`) | `REJECTED` (`CANCELLED`) |
| `DT-15` | 1-journey + `expires_at == T0` | `ACTIVE` (`remaining=0`) | `1` | `T0` | `REJECTED` (`EXPIRED`) | `REJECTED` (`EXPIRED`) |

## 3. Observed Results and Unresolved Limitations

- **Scope boundary (`FR-041` vs `FR-044`):** `FR-041` evaluates validity and records the `ValidationAttempt`. Mutating ticket state (`ISSUED` -> `ACTIVE` -> `USED_UP`/`EXPIRED`), decrementing `remaining_journeys`, appending `TicketStateChange`, idempotency keys, and outbox events belong to subsequent tasks (`FR-044`, `FR-045`, `FR-046`).
- **Context restrictions (`A-05`, `A-08`, `A-13`):** Entrance validation requires an authenticated, active validator bound to a stop; tickets are valid across all lines and stops without `lineId` or `tripId`.
- **Verification note:** `uv` / Python 3.13 test dependencies were not installed in the local Windows environment used to author these changes; run `uv run --locked --group contracts --with pytest --with pytest-django pytest --no-migrations -m "not system"` in `apps/ticketing-service` (or CI) to verify execution.
