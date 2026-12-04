# Decision Record: Strong Consistency for Ticket State & Validation Records (`NFR-030`)

- **Date:** 2026-12-04
- **Related Linear Issue:** `MET-104` (`NFR-030`)
- **Owning Component:** `apps/ticketing-service` (authoritative owner of `Ticket`, `TicketStateChange`, and `ValidationAttempt`)
- **Implementation:**
  - Row-locked ticket selector: `apps/ticketing-service/tickets/selectors.py` (`get_ticket_for_validation`)
  - Transactional validation & reconciliation helpers: `apps/ticketing-service/tickets/services.py` (`process_validation_transaction`, `reconcile_ticket_consistency`)
  - Database constraints: `apps/ticketing-service/tickets/models.py` (`ck_tickets_remaining_journeys_non_negative`, `uq_validation_attempts_validator_idempotency_key`)
- **Verification:**
  - Concurrency, interrupted-commit, and interrupted-response tests: `apps/ticketing-service/tickets/tests/test_validation_api.py` (`@pytest.mark.req("NFR-030")`)

## 1. Chosen Consistency Model

Within `apps/ticketing-service`, ticket entitlement state (`Ticket`, `TicketStateChange`) and validation history (`ValidationAttempt`) are stored in the same service-owned PostgreSQL database. Strong consistency is achieved without prescribing a specific external coordinator by combining:

1. **Single ACID Transaction (`transaction.atomic()`)**: `process_validation_transaction` evaluates validity, inserts the `ValidationAttempt`, updates `Ticket` (`status`, `remaining_journeys`, `activated_at`, `valid_until`, `version`), and appends `TicketStateChange` inside one atomic database transaction.
2. **Pessimistic Row-Level Locking (`SELECT ... FOR UPDATE`)**: `get_ticket_for_validation` locks the target `Ticket` row before evaluating validity so concurrent validation attempts for the same ticket serialize cleanly and cannot double-spend the final journey.
3. **Idempotent Retry Handling**: Optional `Idempotency-Key` + canonical `payload_hash` backed by a partial unique constraint `(validator, idempotency_key)` ensures retried requests after a lost response replay the original outcome without re-executing state changes.
4. **Database Invariant Backstop**: `ck_tickets_remaining_journeys_non_negative` guarantees `remaining_journeys` can never become negative at the storage layer.

## 2. Failure & Concurrency Guarantees

- **Concurrent final-journey uses**: Two distinct simultaneous requests for a ticket with 1 remaining journey serialize on the `Ticket` row lock; the first commits `ACCEPTED` (`remaining_journeys=0`, `status=USED_UP`), and the second reads the committed state and records `REJECTED` (`NO_JOURNEYS_LEFT`).
- **Interrupted commit path**: Any failure inside `process_validation_transaction` before commit rolls back both `ValidationAttempt` and `Ticket`/`TicketStateChange` updates together.
- **Interrupted response path**: Any failure after transaction commit (before HTTP response delivery) leaves both the `ACCEPTED` `ValidationAttempt` and the updated `Ticket` state committed together; subsequent retries with the same `Idempotency-Key` return the committed outcome.

## 3. Limitations

- `ticketing-service` integration tests require PostgreSQL and `uv` and are verified via the GitHub Actions CI suite rather than the local Windows shell.
