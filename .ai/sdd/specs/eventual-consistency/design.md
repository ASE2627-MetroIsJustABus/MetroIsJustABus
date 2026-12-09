# Design — Bounded eventual consistency of derived data (NFR-031)

Implements [requirements.md](requirements.md). Mechanisms that already exist are referenced, not re-decided:
outbox and inbox rules ([conventions.md](../../steering/conventions.md), Events), principle 5 (outages do not block
purchase, validation or consultation), A-03 (boarding attribution), A-06 (notification channels) and the call
timeouts of the [call-timeouts design](../call-timeouts/design.md).

## 1. Consistency model in one paragraph

Each entity has one owner (principle 4). Inside an owner, state changes are strongly consistent: one PostgreSQL
transaction writes the change and its outbox event (NFR-030 for ticketing, A-02 §2.3 for core). **Across** owners,
derived data is eventually consistent. A relay publishes committed outbox rows to RabbitMQ `metro.events` with
publisher confirms. The consumer applies each event in its own transaction, deduplicated by `eventId`, and
acknowledges only after commit. Delivery is at least once, the effect happens once, and the derived data lags the
source by a bounded delay while every component is running (EC-02).

The mechanisms themselves, and what happens when each step is interrupted, are documented and verified for NFR-015
in [nfr-015-consistency.md](../../../docs/testing/nfr-015-consistency.md) (MET-94). This spec adds how long the
derived data may lag, and measures it.

## 2. Flows in scope (EC-01)

| Flow | Source owner → transaction | Event (routing key) | Relay | Consumer → derived data | Duplicates / order | What a reader sees while it lags |
|---|---|---|---|---|---|---|
| **F1** Occupancy from validations | `ticketing-service`: accepted validation commits `ValidationAttempt`, ticket update and `outbox_event` in one transaction | `TicketValidated` v1 (`ticketing.ticket.validated`). Anonymised: stop and server time, no ticket or passenger | `ticketing-relay` (`publish_outbox`, poll 1 s when idle) | `occupancy-consumer` (`consume_occupancy_events`) attributes the boarding (A-03) and recalculates `OccupancyEstimate` for the candidate trips | `BoardingObservation` unique on `eventId` (FR-055). Distinct events are counted once even if they arrive out of order | The previous estimate, which is always labelled an estimate (principle 9). Consumer lag is **not** labelled (§6, G-2) |
| **F2** Notifications from disruptions and network changes | `core-backend`: disruption or network/schedule change commits the change, audit and `outbox_event` in one transaction | `DisruptionChanged`, `TripStatusChanged`, `ScheduleChanged` and the other `core.*` keys bound in `notification-service` | `core-relay` (`publish_outbox`, poll 1 s when idle) | `notification-consumer` (`consume_events`) matches subscriptions and creates `NotificationRecord` and `InboxNotification` | `inbox_event` on `eventId`; unique (`eventId`, `userId`, `channel`) (FR-066). Overlapping subscriptions give one record (FR-065) | The inbox without the new item. Passenger consultation in core already shows the change, because core owns it |

E-mail dispatch after the inbox record is outside the bound (requirements §4).

## 3. Observation points (EC-04)

| Point | F1 occupancy | F2 notification |
|---|---|---|
| **t0 commit** | `ticketing.outbox_event.created_at` of the `TicketValidated` row. It is written inside the validation transaction, so it is at or just before the commit, and the measured delay is never shorter than the real one | `core.outbox_event.created_at` of the change event. External observer: start of the staff `POST` that commits the change (an upper bound that also includes request handling) |
| **t1 published** | `ticketing.outbox_event.published_at` (after the broker confirm) | `core.outbox_event.published_at` |
| **t2 visible** | First moment the committed `OccupancyEstimate` of the attributed trip includes the boarding. This is the row that `GET /api/occupancy/v1/staff/trips/{id}` reads | First successful `GET /api/notifications/v1/inbox` of the subscribed passenger that returns the item |
| **Normal delay** | t2 − t0, checked against 30 s (EC-02) | t2 − t0, checked against 30 s (EC-02) |
| **Recovery delay** | Consumer start → the last retained event is visible, checked against 60 s (EC-03) | Same |

Measured legs: **relay leg** t1 − t0 and **consume leg** t2 − t1. Where one run cannot observe both legs, each leg
is measured separately and the delay is reported as their sum. The evidence says which method it used.

## 4. Why 30 s holds on the normal path (budget)

| Contribution | F1 | F2 | Source |
|---|---|---|---|
| Relay poll wait when idle | ≤ 1 s | ≤ 1 s | `publish_outbox --poll-interval` default 1.0; the relay loops without waiting while rows are pending |
| Publish and confirm | ms | ms | publisher confirms |
| Consumer prefetch and handler | ms to low s | ms to low s | prefetch 10; NFR-042 benchmark: < 0.2 s handler time for 100–200 subscribers |
| Transient-failure retries | ≤ 21 s (TTL queues 1 s, 5 s, 15 s, then DLQ) | **none**: the first failure is dead-lettered (G-1) | `occupancy/events/consumer.py` `DEFAULT_RETRY_DELAYS_MS`; `notifications/events/consumer.py` `on_message` |
| **Worst case while running** | ≈ 23 s + handler time | ≈ 1 s + handler time | — |

The bound does **not** cover a relay restart after a broker connection loss. In that case the relay exits and the
container restart policy brings it back (call-timeouts CT-05). This counts as an outage (§5).

## 5. Outage and recovery behaviour (EC-03, EC-05)

| Failure | Source operation | Events | On recovery | Bound |
|---|---|---|---|---|
| Consumer down (occupancy or notification); alert `QueueBacklog` after 30 s | Unaffected: validation, purchase, consultation and staff changes still commit (NFR-020) | Retained in the durable consumer queue (persistent messages) | Consumer drains the queue; duplicates are no-ops | EC-03: drained ≤ 60 s after consumer start |
| Relay down or restarting; alert `OutboxBacklog` after 120 s | Unaffected | Rows stay `PENDING` in the producer's `outbox_event` | Relay republishes with the same `eventId` | EC-03 applies from relay start (the backlog sits in the outbox instead of the queue). Not measured separately |
| Broker down | Unaffected; relays and consumers exit non-zero (CT-05) | Outbox rows stay `PENDING`. Queued messages survive a broker restart (durable queues, persistent messages) | Relays and consumers restart; relays republish `PENDING` rows | As relay down. Not measured separately |
| Event dead-lettered (occupancy: after 4 attempts; notification: after 1) | Unaffected | In `{queue}.dlq` | **Manual**: an operator inspects the DLQ and republishes | **No bound.** No alert today (G-1, G-3) |
| Producer or consumer database lost, broker storage lost | Per backup and recovery procedure | Possibly lost | [runbook](../../../docs/operations/runbook.md) | **No bound** (principle 5) |

## 6. Gaps found (not fixed here, D-EC-3)

| ID | Gap | Effect on NFR-031 | Proposed follow-up |
|---|---|---|---|
| G-1 | `notification-service` has no retry queues. Any handler exception sends the event to the DLQ at once (also recorded by MET-94 in nfr-015-consistency.md). | A transient database error during F2 leaves the notification outside every bound until manual replay. | Add the same TTL retry ladder as occupancy (conventions.md, Events: "retried with backoff, then sent to the DLQ"). |
| G-2 | Occupancy `STALE` only reflects the trip projection sync from core (`OCCUPANCY_PROJECTION_STALE_AFTER_MINUTES` = 60). It does not reflect consumer lag. | During an occupancy consumer outage, estimates can lag without a label (principle 9, NFR-024). | Mark estimates stale when the consumer's last processed event or queue age passes a threshold. Needs its own requirement. |
| G-3 | `QueueBacklog` (queue not drained for 30 s) and `OutboxBacklog` (pending > 120 s) detect outages, but `QueueBacklog` excludes `*.dlq` on purpose and no other rule watches DLQ depth ([alerts.yml](../../../observability/prometheus/alerts.yml)). | A dead-lettered event, which has no bound, is not detected automatically. | Add a DLQ-depth alert and a runbook entry for replay (NFR-072). |
| G-4 | No harness runs ticketing and occupancy together: the disposable MET-83 compose stack has no occupancy-service, and `run_propagation_delay.py` does not start it. | F1 is not measured end to end in one run; its two legs are measured separately and added (§3). | Add the occupancy roles to `run_propagation_delay.py` (needs projections synced from core, A-03), or measure on the dev Swarm stack. |

## 7. Verification

| What | How | Where |
|---|---|---|
| F1 consume leg, normal path, real RabbitMQ and PostgreSQL | Continuous consumer in a thread; publish validations one at a time and poll the estimate | `apps/occupancy-service/occupancy/tests/test_nfr031_propagation.py` (`integration`, `req("NFR-031")`) |
| F1 worst-case retry ladder | Handler fails 3 times; event visible after the 4th attempt with the production retry delays, within 30 s | same file |
| F1 recovery | Backlog published with the consumer stopped; consumer started; drain time measured | same file |
| F1 relay leg, F2 end to end, F2 recovery | Real service processes (core-api, core-relay, notification-api, notification-consumer, ticketing-relay) started with uv on throw-away PostgreSQL and RabbitMQ containers: ticketing validation → outbox `published_at`; staff disruption → inbox; notification consumer stopped and started with a backlog | `tests/system/run_propagation_delay.py` → `docs/testing/nfr-031-propagation-delay/results.json` |
| Results and limitations | Measured values, method, workload and known limitations | [docs/testing/nfr-031-propagation-delay.md](../../../docs/testing/nfr-031-propagation-delay.md) |
