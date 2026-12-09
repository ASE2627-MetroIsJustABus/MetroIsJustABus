# NFR-013: retries and duplicates cause no repeated effects

NFR-013 says: "Retries and duplicate messages or requests shall not cause repeated effects; idempotency keys or
equivalent for ticket purchase, validation, occupancy updates and notification sending."

This page has three parts:
- for each operation, the mechanism that stops a repeated effect and the test that proves it;
- the key, its scope, its lifetime and what a replay returns;
- the defect and the open team decisions found while checking (MET-92, 2026-12-08).

No service code was changed. MET-98 (NFR-022) is changing service code at the same time.

## Scenarios

- **Lost-response retry.** The caller sends the request again with the same key because it did not get the
  answer. For a consumer this means the message is redelivered because it was not acknowledged.
- **Duplicate.** The same request is sent again or in parallel with the same key, or the same event is delivered
  twice.
- **Distinct concurrent.** Different requests or events, with different keys or eventIds, arrive at the same time.
  Each must take effect exactly once and none may be merged into another.

Tests marked **(new)** were added by MET-92. Paths are relative to the service folder.

## Matrix

| Operation | Scenario | Mechanism | Test that proves it |
|---|---|---|---|
| Ticket purchase (ticketing-service) | Lost-response retry | Unique `(passenger_id, idempotency_key)` on `Purchase` (`uq_purchases_passenger_key`). The stored response is replayed. Payment key = purchase id, so the payment is charged once. | `purchases/tests/test_nfr012_payment_timeouts.py::test_client_retry_with_the_same_key_replays_pending_without_calling_payment_sim_again`; `purchases/tests/test_reconciler.py::test_as07_approved_but_response_lost_is_replayed_with_the_same_key_and_charged_once`; `purchases/tests/test_purchase_api.py::test_completion_replays_after_retirement_and_rejects_changed_payload` |
| | Duplicate (10 parallel, same key) | Same unique constraint, plus `uq_tickets_purchase` (one ticket per purchase) and a row lock when finalizing | `purchases/tests/test_purchase_api.py::test_concurrent_purchase_retries_create_one_purchase_and_ticket`; `purchases/tests/test_reconciler.py::test_concurrent_finalization_of_one_purchase_issues_exactly_one_ticket` |
| | Distinct concurrent (5 keys, one passenger) | Each key is its own purchase with its own payment key | **(new)** `purchases/tests/test_nfr013_retry_safety.py::test_concurrent_purchases_with_distinct_keys_each_issue_exactly_one_ticket` |
| Validation (ticketing-service) | Lost-response retry | Partial unique `(validator, idempotency_key)` on `ValidationAttempt` (`uq_validation_attempts_validator_idempotency_key`). The recorded outcome is replayed. | `tickets/tests/test_validation_api.py::test_retry_after_simulated_timeout_replays_single_record_and_distinguishes_new_use`. **Defect (MET-195 / PR #80):** a retry with a later device time is refused (see below). |
| | Duplicate (sequential) | Same constraint, with a payload-hash check | `tickets/tests/test_validation_api.py::test_duplicate_validation_request_records_at_most_once_and_preserves_entitlement`; `::test_reused_idempotency_key_with_different_payload_returns_409` |
| | Duplicate (6 parallel, same key; known and unknown ticket) | Same constraint. The `IntegrityError` from a lost race is resolved by reading the winning attempt. The ticket row is locked. | **(new)** `tickets/tests/test_nfr013_retry_safety.py::test_parallel_requests_with_the_same_key_record_one_attempt_and_consume_one_journey` |
| | Distinct concurrent (different keys, same ticket) | Ticket row lock (`select_for_update`) during the journey decrement | `tickets/tests/test_validation_api.py::test_concurrent_distinct_validations_on_single_remaining_journey_allow_at_most_one`; `::test_concurrent_validations_cannot_exceed_multi_journey_ticket_limit` |
| Occupancy boarding update (occupancy-service) | Lost-response retry (redelivery after a failure) | Unique `BoardingObservation.event_id` = `TicketValidated` eventId. Processing is atomic, so a failed attempt leaves nothing. | `occupancy/tests/test_idempotency.py::test_out_of_order_boarding_and_trip_events_and_failed_trip_event_retry`; `::test_real_rabbitmq_bounded_retries_non_blocking_queue_and_isolated_dlq_routing` |
| | Duplicate event | Same unique `event_id`; returns `DUPLICATE` | `occupancy/tests/test_idempotency.py::test_duplicate_and_distinct_events_preserve_shared_stop_split_shares_and_aggregates` |
| | Distinct concurrent (+ duplicates) | Unique `event_id` plus a lock on `OccupancyEstimate` | `occupancy/tests/test_idempotency.py::test_eight_parallel_distinct_and_duplicate_boarding_events_on_postgresql`; `occupancy/tests/test_capacity_and_estimates.py::test_concurrent_recalculations_do_not_lose_boarding_updates_on_postgresql` |
| Notification delivery (notification-service) | Lost-response retry (a channel fails, then the event is redelivered) | Unique `NotificationRecord(event_id, passenger_id, channel)`. A `DELIVERED` row is skipped and a `FAILED` row is retried. A failure rolls back the inbox row. | `notifications/tests/test_deduplication.py::test_redelivery_after_simulated_channel_response_failure`; `::test_redelivery_after_hard_exception_with_raise_on_failure`; `notifications/tests/test_ticket_purchased.py::test_delivery_failure_rolls_back_all_state_and_replay_can_succeed` |
| | Duplicate event | Unique `InboxEvent.event_id` and `InboxNotification(passenger_id, event_id)`; returns `already_processed` | `notifications/tests/test_deduplication.py::test_redelivery_does_not_send_duplicate_notifications`; `notifications/tests/test_ticket_purchased.py::test_redelivery_is_deduplicated`; `::test_concurrent_redeliveries_create_one_confirmation` (PostgreSQL only; see the notes) |
| | Distinct events (same passenger) | The dedup scope is the eventId, so distinct events are never merged | **(new)** `notifications/tests/test_nfr013_retry_safety.py::test_distinct_events_for_one_passenger_each_notify_once_even_when_redelivered`; `notifications/tests/test_deduplication.py::test_multi_passenger_deduplication_and_partial_retry` |
| Outbox publish (ticketing-service) | Lost confirm | The row stays `PENDING` until the broker confirms, then is republished with the same `event_id` (unique) | `outbox/tests/test_nfr012_rabbitmq_connection.py::test_unconfirmed_publish_leaves_the_row_pending`; `outbox/tests/test_outbox_publisher.py::test_retry_republishes_with_the_same_event_id` |
| | Duplicate publish | The consumer's inbox (rows below) absorbs it. The eventId is deterministic (uuid5 of the event key), so the same fact always has the same id. | `outbox/tests/test_outbox_rabbitmq.py::test_completed_purchase_event_is_published_once_and_matches_the_contract`; deterministic id: `uuid5` of the purchase or attempt id in `purchases/services.py::_ticket_purchased_envelope` and `tickets/services.py::_ticket_validated_envelope` |
| | Concurrent relays | `select_for_update(skip_locked=True)` | `outbox/tests/test_outbox_publisher.py::test_skips_rows_locked_by_another_relay` |
| Inbox consume (notification, occupancy) | Lost ack (redelivery) | Unique `inbox_event.event_id`. The ack is sent after commit. | `notifications/tests/test_purchase_relay_rabbitmq.py::test_committed_purchase_relay_consumer_and_redelivery`; `notifications/tests/test_outage_recovery.py::test_redelivery_after_recovery_does_not_duplicate_notifications` |
| | Duplicate | Same | `notifications/tests/test_e2e_outage_recovery.py::test_e2e_replayed_retained_events_produce_no_duplicate_effects`; occupancy rows above |
| | Concurrent same event | Same unique constraint; the loser sees `IntegrityError` and returns duplicate | `occupancy/tests/test_idempotency.py::test_eight_parallel_distinct_and_duplicate_boarding_events_on_postgresql`; `notifications/tests/test_ticket_purchased.py::test_concurrent_redeliveries_create_one_confirmation` (see the notes) |

## Keys: scope, lifetime, replay

| Operation | Key | Scope | Lifetime | Replay returns |
|---|---|---|---|---|
| Purchase | `Idempotency-Key` header (UUID). Required: a missing or malformed key gives 400 (PUR-FR-03). | Per passenger: unique `(passenger_id, idempotency_key)` (PUR-FR-05). | Never expires. The key lives on the purchase row, which is never hard-deleted (N-10). | Same key and payload: the stored terminal status and body, or `202` with the current pending state (PUR-FR-04). Different payload: `409 IDEMPOTENCY_KEY_REUSED`. A pre-payment rejection does not store the key (PUR-FR-16, N-07). |
| Payment charge (payment-sim) | Purchase id (N-05) | Global: unique `idempotency_key` | Kept with the payment row. No cleanup in code. Retention: **not defined**. | Same key and payload: the stored result, with no second charge. Different payload: `409 IDEMPOTENCY_KEY_REUSED`. |
| Validation | `Idempotency-Key` header (UUID). **Optional in code** (`extract_optional_idempotency_key`). A malformed key gives 400. | Per validator device: unique `(validator, idempotency_key)` where the key is not null. | Kept: attempts are history (design §4, FR-103). Retention follows A-09 (MET-162), which is open. | Same key and payload hash: the recorded outcome (`200`, same body). Different hash: `409 IDEMPOTENCY_KEY_REUSED`. The hash covers `ticketId`, `usedAt` and `validatorId`; the spec says `ticketId` only (defect below, tracked in MET-195 / PR #80). |
| Occupancy boarding update | `TicketValidated` eventId | Global in occupancy-service: unique `BoardingObservation.event_id`; `InboxEvent.event_id` for trip events | Stored forever. There is no cleanup in code. Retention: **not defined**. | `DUPLICATE`. The message is acknowledged with no effect. |
| Notification delivery | eventId (inbox), then `(event_id, passenger_id, channel)` (delivery) | Global eventId per service. Delivery is per passenger and channel. | Stored forever. There is no cleanup in code. Retention: **not defined**. | `already_processed`. The message is acknowledged; nothing is sent. A `FAILED` record is retried, and its attempt count goes up. |
| Outbox publish | `event_id` (unique, uuid5 of the event key) | Global | Published rows stay. There is no cleanup in code. Retention: **not defined**. | The same `event_id` is published again; consumers deduplicate it. |

Email (SMTP) delivery is retried with recorded attempts. It cannot be exactly-once after an uncertain send
outcome (principle 2), and this is documented, not a defect.

## Defect found

**Validation retry with a later device time is refused (TV-AC-10b, tracked in MET-195 / PR #80).**
- Spec: TV-REQ-06, TV-AC-10b and design §4 ("Compute `payload_hash` from `ticketId` only. `deviceTime` is
  excluded", review finding F-03). A retry with the same key and ticket and a device time 5 s later must return the
  first result.
- Code: `tickets/services.py::compute_validation_payload_hash` hashes `ticketId`, `usedAt` and `validatorId`.
- Observed: the retry gets `409 IDEMPOTENCY_KEY_REUSED`, so a validator that re-reads its clock on retry refuses a
  passenger whose ticket was already accepted.
- The test that shows it was written and run with `@pytest.mark.req("NFR-013")`, `@pytest.mark.req("FR-045")`. It
  fails with `assert 409 == 200`.
- The test is **not** in this branch. Service code may not change here, and the gates must pass. The fix and
  regression test are tracked in **MET-195** (PR #80); the test is kept below for reference:

```python
@pytest.mark.req("FR-045")
def test_retry_with_the_same_key_and_a_later_device_time_replays_the_first_result(
    validator_client, active_validator, passenger_id, ticket_type
):
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    key = str(uuid.uuid4())
    first_time = datetime(2026, 12, 4, 18, 0, 0, tzinfo=UTC)
    payload = {"ticketId": str(ticket.id), "validatorId": str(active_validator.id), "usedAt": first_time.isoformat()}
    first = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=key)
    retry_payload = {**payload, "usedAt": (first_time + timedelta(seconds=5)).isoformat()}
    retry = validator_client.post(VALIDATIONS_URL, data=retry_payload, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert first.status_code == 200
    assert retry.status_code == 200, retry.content  # observed: 409 IDEMPOTENCY_KEY_REUSED
    assert retry.json() == first.json()
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 1
    ticket.refresh_from_db()
    assert ticket.remaining_journeys == 9
```

## Open team decisions (principle 11)

1. **Validation without an idempotency key.**
   - TV-REQ-01 describes a request "with an idempotency key", but the code accepts a request with no key.
   - Such a request is not deduplicated: a retry without a key consumes a second journey.
   - Decide whether a missing key is rejected with 400 (as for purchases) or stays optional.
2. **Retention of idempotency and inbox/outbox records.** Nothing in code or specs defines it for:
   - `inbox_event` in notification-service and occupancy-service;
   - `BoardingObservation`, `NotificationRecord`, `outbox_event`;
   - payment-sim payments.

   Today the rows are kept forever. If a cleanup is added, it must keep each key longer than the broker's longest
   redelivery window, or a late redelivery would apply twice. Validation attempts wait for A-09 (MET-162).

## Notes

- `notifications/tests/test_ticket_purchased.py::test_concurrent_redeliveries_create_one_confirmation` never runs in
  CI:
  - it is marked `integration`, and the notification CI job runs `-m "not integration and not system"`;
  - the tests use in-memory SQLite (`config/test_settings.py`), and the test skips itself when the database is not
    PostgreSQL.

  The same unique-inbox mechanism is covered under PostgreSQL by occupancy's
  `test_eight_parallel_distinct_and_duplicate_boarding_events_on_postgresql`.
- The new ticketing tests that need PostgreSQL (row locks) skip themselves on SQLite. They run in the ticketing CI
  job and in `scripts/ci-check.sh`, which use PostgreSQL 17.
