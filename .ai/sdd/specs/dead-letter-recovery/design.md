# Dead-letter retention and recovery — design (MET-95 / NFR-016)

Requirements: [requirements.md](requirements.md). Conventions: [conventions.md](../../../steering/conventions.md),
Events ("Retry and dead-letter transfers must also preserve messages if their destination is unavailable, using
supported at-least-once dead-lettering or confirmed republishing before acknowledging the original delivery").

## 1. Topology (unchanged)

| Consumer | Queue | Retry | Dead-letter |
|---|---|---|---|
| occupancy-service | `occupancy-service.events` | `{queue}.retry.1..3` (TTL 1 s, 5 s, 15 s) via `metro.events.retry` | `occupancy-service.events.dlq` via `metro.events.dlx` |
| notification-service | `notification-service.events` | none (first failure is terminal) | `notification-service.events.dlq` via `metro.events.dlx` |

Each DLQ is bound to `metro.events.dlx` with its own name as routing key, never `#`, so one consumer's failures
never reach another's DLQ. No queue argument changes: existing broker queues stay compatible.

## 2. Terminal failure path (DLR-01 to DLR-03)

A failure is terminal for a poison message (occupancy `PoisonEventError`), when occupancy's retries are exhausted,
and on any notification failure. The consumer then:

1. builds headers = original headers + `x-original-exchange` / `x-original-routing-key` (kept from the first hop)
   + `x-failure-error-type`, `x-failure-error-message` (one line, at most 500 characters; for Pydantic
   validation errors only locations and messages, never input values), `x-failure-failed-at` (UTC, from the
   service clock), `x-failure-queue`, `x-failure-retries`;
2. publishes the unchanged body to `metro.events.dlx` with routing key `{queue}.dlq`, persistent, `mandatory`, on
   the consumer channel, which `setup_topology` puts in publisher-confirm mode once;
3. acknowledges the original only when the publish is confirmed and not returned;
4. otherwise (no confirm mode, broker nack, unroutable, channel error) rejects with `requeue=False`, the behaviour
   before MET-95, so the queue's `x-dead-letter-*` arguments still move the message with the broker's `x-death`.

If the process dies between 2 and 3, the delivery is redelivered: it is processed (inbox deduplication makes an
already-applied event a no-op) or dead-lettered again, so the DLQ may hold two copies of one `eventId`. Replaying
both has one effect (section 3).

The error message may contain business identifiers (it comes from the exception), but never more than the payload
already stored in the same message; payloads stay out of logs (NFR-056).

## 3. Inspection and replay (DLR-04, DLR-05)

`metro_common.dead_letter.DeadLetterQueue` works on any AMQP 0-9-1 channel and has no pika import (metro_common
holds cross-cutting plumbing only; services pass `pika.BasicProperties`). Each service exposes it as
`manage.py dead_letters [--queue Q] list [--limit N] [--show-payload]` and
`manage.py dead_letters [--queue Q] replay (--event-id ID ... | --all) [--limit N]`, printing one JSON object per
message. The command declares nothing: it passively checks that the queue and DLQ exist.

- **list:** `basic_get` without ack up to `limit`, then one `basic_nack(multiple=True, requeue=True)`. Each message is
  seen once per run and all are returned; a crashed run's unacked messages are requeued when the channel closes.
- **replay:** enables publisher confirms, takes up to `limit` messages, and for each selected one publishes a copy
  through the default exchange to the consumer's own queue (not to `metro.events`, so other consumers are not
  re-notified) with `x-retry-count` and `x-death` removed, `x-replay-count` incremented and `x-replayed-at` set.
  The DLQ message is acked only after the copy is confirmed; unselected or failed ones are requeued.
- **No duplicate effect:** consumers deduplicate by envelope `eventId` in `inbox_event` (notification) and the
  boarding observation's unique event id (occupancy), so a replay of an event that was already applied, or a second
  replay, changes nothing. A message without a usable `eventId` is poison and returns to the DLQ.
- notification-service classifies an event by `x-original-routing-key` when present, because a replay arrives with
  the queue name as routing key.

## 4. Alerting (DLR-06)

`DeadLetterRetained`: `rabbitmq_detailed_queue_messages{queue=~".*\\.dlq"} > 0` for 1 minute, severity warning.
`QueueBacklog` keeps excluding DLQs. The runbook section names the inspection and recovery commands.

## 5. Producer side (already implemented, no change)

An event the outbox relay cannot publish (broker down, unconfirmed, unroutable) stays `PENDING` in `outbox_event`
with its `attempts` counter and is retried by the relay; `OutboxBacklog` fires after 2 minutes. The table is the
inspection point; nothing is discarded.

## 6. Limitations

- Fallback path: RabbitMQ dead-letters classic queues at most once. If the confirmed copy fails *and* the broker's
  own dead-lettering cannot route (for example the DLX was deleted), the message is lost. Quorum queues with
  at-least-once dead-lettering would close this; changing queue type is a migration decision for the team.
- No retention limit or purge command: a DLQ grows until an operator replays or purges it (management UI).
- notification-service has no retry queues, so transient failures there go to the DLQ after one attempt and need
  an operator replay.
- Local verification used RabbitMQ 3.12 and PostgreSQL 16; CI uses RabbitMQ 4 and PostgreSQL 17.
