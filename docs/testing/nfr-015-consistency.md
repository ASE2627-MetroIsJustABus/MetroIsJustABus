# NFR-015: consistency of operations that span several components

NFR-015 says: "Operations spanning several components shall use a mechanism that keeps data consistent (outbox,
saga or reconciliation), and the chosen approach shall be documented."

This page covers the mechanism chosen for each multi-component workflow and where it is implemented; what persists
and how it recovers at every interruption point, with the test or run that proves it (or a gap); and a live run that
interrupts the purchase → notification workflow before publication and before consumption (MET-94, 2026-12-08).

No service code was changed. Two tests were added for cells that had none (marked **new**).

## Mechanism per workflow

Every service owns its database, and there is no shared database (principle 1, NFR-032). So a multi-component
operation is never one transaction. The project uses the same three building blocks everywhere:

1. **Local transaction + transactional outbox.** The state change and the event row are written in one database
   transaction. A separate relay publishes `PENDING` rows with publisher confirms and marks them `PUBLISHED` only
   after the broker confirms. Event ids are deterministic (uuid5), so a republish carries the same `event_id`.
   ([tech-stack.md](../../.ai/steering/tech-stack.md), "Publishing straight to the broker after a database commit
   can lose an event".)
2. **Idempotent consumer with an inbox.** The consumer records the `event_id` under a unique constraint, in the same
   transaction as its effects, and acks only after the commit. A redelivery is recognised and has no second effect
   (NFR-013).
3. **Reconciliation** for the one synchronous call whose outcome can be unknown: the payment. The purchase stays
   `PENDING`, and a background reconciler replays the payment with the same idempotency key (the purchase id) until
   it is approved or declined
   ([ticket-purchase design §6.3](../../.ai/sdd/specs/ticket-purchase/design.md#63-reconciler-managepy-reconcile_purchases-one-foreground-process)).

Why not a distributed transaction or a saga with compensation:
- There is no transaction manager spanning PostgreSQL, RabbitMQ and payment-sim, and two-phase commit would couple
  the availability of every service to every other (NFR-020).
- The only external effect that could need undoing is a charge. Because payment-sim is idempotent by key, the
  uncertain case is resolved by **finishing** the operation (replay), not by undoing it. A declined replay fails the
  purchase without a ticket, so no compensating refund is needed.
- Downstream effects (notification, occupancy estimate) are derived views. A delay there never invalidates the
  purchase or validation, so they follow eventually rather than inside the purchase.

| Workflow | Steps | Mechanism | Implemented in |
|---|---|---|---|
| **Purchase** | ticketing → payment-sim → ticket + `TicketPurchased` → notification confirmation | Purchase row as idempotency record. Payment idempotent by key, with reconciliation for unknown outcomes. Ticket, state change and outbox row in one transaction. Relay. Notification inbox. | [`purchases/services.py`](../../apps/ticketing-service/purchases/services.py) (`finalize_approved`, `reconcile_purchase`); [`purchases/management/commands/reconcile_purchases.py`](../../apps/ticketing-service/purchases/management/commands/reconcile_purchases.py); [`outbox/services.py`](../../apps/ticketing-service/outbox/services.py) (`enqueue`); [`outbox/publisher.py`](../../apps/ticketing-service/outbox/publisher.py); [`payments/services.py`](../../simulators/payment-sim/payments/services.py); notification [`inbox/services.py`](../../apps/notification-service/inbox/services.py) (`record_inbox_event`), [`notifications/events/ticket_purchased.py`](../../apps/notification-service/notifications/events/ticket_purchased.py), [`consumer.py`](../../apps/notification-service/notifications/events/consumer.py) (ack after commit) |
| **Validation** | ticketing validation → `TicketValidated` → occupancy boarding attribution | Attempt, journey decrement, state change and outbox row in one transaction (ticket row locked). Relay. Occupancy idempotent consumer: unique `BoardingObservation.event_id` and `inbox_event`, atomic handler, ack after commit, bounded retry queues and DLQ. | [`tickets/services.py`](../../apps/ticketing-service/tickets/services.py) (`process_validation_transaction`); occupancy [`events/handler.py`](../../apps/occupancy-service/occupancy/events/handler.py), [`events/consumer.py`](../../apps/occupancy-service/occupancy/events/consumer.py), [`services.py`](../../apps/occupancy-service/occupancy/services.py) (`attribute_boarding_event`) |
| **Staff disruption / schedule change** | core staff API → core events → notification (affected passengers) and occupancy (`Trip*`, `ScheduleChanged`) | Core local transaction + outbox, and the core relay. Notification inbox. Occupancy inbox, plus version ordering of `Trip*` events (older versions ignored). | core [`outbox/services.py`](../../apps/core-backend/outbox/services.py), [`outbox/publisher.py`](../../apps/core-backend/outbox/publisher.py); notification as above; occupancy [`events/handler.py`](../../apps/occupancy-service/occupancy/events/handler.py) |

## Interruptions

Notes on reading the table:
- Paths are relative to each service's folder.
- "Live" means a run on the local MET-83 stack.
- **Gap** means no test or run proves that cell.

### Purchase → notification

| Interruption point | What persists | How it recovers | Proof |
|---|---|---|---|
| Before the local commit (outbox write fails) | Nothing new; the purchase stays `PENDING` | Transaction rolled back; finalization retried (reconciler) with one ticket and one event | `purchases/tests/test_purchase_api.py::test_failed_outbox_insert_rolls_back_issuance_and_can_be_retried` |
| Payment outcome unknown (timeout, lost response) | Purchase `PENDING`, no ticket, no event; the client gets `202` | Reconciler replays the payment with the same key; one charge, one ticket, one event; a decline fails the purchase without a ticket | `purchases/tests/test_nfr012_payment_timeouts.py::test_payment_failure_returns_202_pending_without_ticket_or_event`; `purchases/tests/test_reconciler.py::test_as06_timeout_is_completed_by_the_reconciler_with_one_ticket_and_one_event`, `::test_as07_approved_but_response_lost_is_replayed_with_the_same_key_and_charged_once`, `::test_concurrent_finalization_of_one_purchase_issues_exactly_one_ticket`; `purchases/tests/test_reconciler_payment_sim.py::test_as06_slow_payment_is_completed_by_the_reconciler_with_one_real_charge` (real payment-sim) |
| After commit, before publication (relay down, broker down or unconfirmed) | Ticket, plus outbox row `PENDING` | The relay publishes it when it runs again, with the same `event_id`; marked `PUBLISHED` only after the broker confirms | **Live (a) below**; `outbox/tests/test_outbox_publisher.py::test_failed_publish_leaves_event_pending`, `::test_marks_published_only_after_the_broker_confirms`, `::test_retry_republishes_with_the_same_event_id`; `outbox/tests/test_nfr012_rabbitmq_connection.py::test_unconfirmed_publish_leaves_the_row_pending`, `::test_connection_lost_while_publishing_stops_the_pass_and_leaves_rows_pending` |
| After publication, before consumption (consumer down) | Row `PUBLISHED`; the message is in the durable queue | Consumed when the consumer starts; exactly one inbox event and notification | **Live (b) below**; notification `notifications/tests/test_outage_recovery.py::test_notification_events_retained_in_broker_during_outage`, `::test_recovery_reconciles_multiple_retained_events_without_loss` |
| During consumption: committed, but no ack (crash or lost connection) | Inbox event, inbox notification and record committed; the message is still unacked | Broker redelivers; the inbox recognises it (`already_processed`), acks, no second effect | **new** notification `notifications/tests/test_nfr015_interrupted_consumption.py::test_connection_lost_after_commit_before_ack_redelivery_is_acked_with_one_effect`; `notifications/tests/test_ticket_purchased.py::test_redelivery_is_deduplicated`, `::test_routing_registration_and_ack_after_transaction_commit` |
| During consumption: failure before the commit | Nothing (the transaction is rolled back); the message is nacked without requeue, so it goes to the DLQ | A replay of the message succeeds with one effect. **Gap:** no automatic retry for transient failures (see below) | `notifications/tests/test_ticket_purchased.py::test_delivery_failure_rolls_back_all_state_and_replay_can_succeed`; `notifications/tests/test_deduplication.py::test_redelivery_after_hard_exception_with_raise_on_failure` |

### Validation → occupancy

| Interruption point | What persists | How it recovers | Proof |
|---|---|---|---|
| Before the local commit (outbox write fails) | Nothing: no attempt, no decrement, no state change, no event; the validator gets `500` | Validator retries with the same key; one attempt, one journey, one event | **new** `tickets/tests/test_nfr015_validation_atomicity.py::test_failed_outbox_write_rolls_back_the_validation_and_the_retry_applies_once` |
| After commit, before publication | Attempt and decrement, plus outbox row `PENDING` | Same ticketing relay and outbox as purchase | The outbox tests above (shared publisher); `outbox/tests/test_outbox_publisher.py::test_hundred_failed_validations_do_not_starve_newer_ticket_purchased_events` |
| After publication, before consumption (occupancy consumer down) | Message in the durable occupancy queue | Consumed on restart | **Gap:** no test or run stops the occupancy consumer. The mechanism is the same durable queue as notification, but it is not proven for occupancy. |
| During consumption: failure, or crash before ack | Nothing (atomic handler, ack after commit) | Bounded TTL retry queues, then DLQ; a redelivery is deduplicated by `event_id` | occupancy `occupancy/tests/test_idempotency.py::test_out_of_order_boarding_and_trip_events_and_failed_trip_event_retry`, `::test_duplicate_and_distinct_events_preserve_shared_stop_split_shares_and_aggregates`, `::test_eight_parallel_distinct_and_duplicate_boarding_events_on_postgresql`, `::test_real_rabbitmq_bounded_retries_non_blocking_queue_and_isolated_dlq_routing` |
| Payment outcome unknown | — | not applicable | — |

### Staff disruption / schedule change → notification, occupancy

| Interruption point | What persists | How it recovers | Proof |
|---|---|---|---|
| Before the local commit | Nothing | The staff request fails; nothing to recover | core `outbox/tests/test_relevant_events.py::test_outbox_enqueue_requires_atomic_transaction_and_rolls_back_on_failure` |
| After commit, before publication (core relay or broker down) | Change, plus outbox row `PENDING` | Core relay publishes it later | core `outbox/tests/test_nfr012_rabbitmq_connection.py::test_unreachable_broker_leaves_rows_pending_and_untouched`, `::test_unconfirmed_publish_leaves_the_row_pending`, `::test_connection_lost_while_publishing_stops_the_pass_and_leaves_rows_pending`; `outbox/tests/test_outbox_publisher.py::test_outbox_publisher_keeps_unconfirmed_or_unroutable_events_pending_for_retry` |
| After publication, before consumption (notification consumer down) | Message in the queue | Delivered once after restart | **Live (MET-89)**: [nfr-010-sync-async.md](nfr-010-sync-async.md). The notification consumer was stopped; the queue held 1 message and the inbox 0; after restart, the notification arrived in 2.74 s, "still exactly 1 after 5 more seconds". |
| During consumption (notification) | Same as for purchase | Same as for purchase | notification `notifications/tests/test_deduplication.py::test_redelivery_does_not_send_duplicate_notifications`, `::test_redelivery_after_simulated_channel_response_failure`; `notifications/tests/test_outage_recovery.py::test_redelivery_after_recovery_does_not_duplicate_notifications` |
| During consumption (occupancy `Trip*` / `ScheduleChanged`) | Atomic handler; older versions ignored | Retry queues; deduplicated by `event_id` | occupancy `test_idempotency.py::test_out_of_order_boarding_and_trip_events_and_failed_trip_event_retry` |

## Live run: purchase → notification

`uv run tests/system/run_consistency.py --out docs/testing/nfr-015-consistency`.

The script uses the existing MET-83 runner (`after(project)` hook) on the disposable local stack. A throw-away
passenger buys tickets through the web proxy with payment token `sim_approve`; the password lives in memory only.
Counts are read in each owning service per purchase:
- ticketing: tickets and outbox rows by `payload.purchaseId`;
- RabbitMQ: `rabbitmqctl list_queues`;
- notification: inbox events, inbox notifications and records by the outbox row's `event_id`.

Evidence: [`results.json`](nfr-015-consistency/results.json), project `met83-cfee0e59f8d4`, revision `b958ae1`.

| Scenario | Interrupted state | After recovery | Recovery time |
|---|---|---|---|
| **(a) before publication**. The ticketing `relay` was stopped (`exited`) at 20:24:29.513 UTC. Purchase `118c8a18-…` answered **201**. | 1 ticket; outbox row **PENDING**, 0 attempts; queue `notification-service.events` empty (0 ready, 0 unacked); **0** inbox events, **0** notifications, **0** records | 1 ticket; 1 outbox row **PUBLISHED** (1 attempt); **1** inbox event, **1** inbox notification, **1** record (`DELIVERED`); queue empty | relay started 20:24:42.490, consistent 13.7 s later (20:24:56.180) |
| **(b) after publication, before consumption**. `notification-consumer` was stopped (`exited`) at 20:25:03.340 UTC. Purchase `fdf238de-…` answered **201**. | 1 ticket; outbox row **PUBLISHED**; **1** message ready in the queue; **0** inbox events, **0** notifications, **0** records | 1 ticket; 1 row **PUBLISHED**; **1** inbox event, **1** inbox notification, **1** record (`DELIVERED`); queue drained to 0 | consumer started 20:25:17.062, consistent 6.2 s later (20:25:23.216) |

In both scenarios the purchase itself succeeded immediately, and no partial effect remained after recovery. There
was no second ticket, outbox row or notification.

## Gaps and findings

- **Notification: transient consumption failures go to the DLQ without retry.**
  - `NotificationEventConsumer.on_message` nacks with `requeue=False` on any exception, including a transient one
    such as its database being unavailable. The handler's transaction rolls back, so no partial effect remains.
  - But the message waits in `notification-service.events.dlq`, and the repository has no replay command, so recovery
    is a manual replay.
  - occupancy-service, by contrast, has bounded retry queues. Bringing the same retry to notification-service is a
    service-code change and was not made here (MET-94 changes no service code).
- **Occupancy consumer stopped:** no test or run stops the occupancy consumer between publication and consumption.
- **No compensation step exists by design:**
  - a declined replay fails the purchase without a ticket;
  - a permanently failed notification leaves a `FAILED` record and does not undo the purchase. Notifications are a
    derived effect (NFR-020).
- **Notification's concurrent-redelivery test never runs in CI:** it needs PostgreSQL and is marked `integration`
  (see NFR-013, MET-92).
- **Scope of the live run:** it covers the purchase workflow only. The staff-change workflow relies on the MET-89 run;
  the validation workflow relies on unit and integration tests.
