# NFR-010 — Synchronous and asynchronous communication (MET-89)

Linear: [MET-89](https://linear.app/metroisjustabus-ase/issue/MET-89). NFR-010: use synchronous communication where an
immediate answer is required, and asynchronous, event-based communication where appropriate (for example change
events driving notifications). Branch `MET-89-sync-async`, rebased onto `origin/main` `80cf42f` (live run recorded on base `10b2e45`).

The general rationale is in [tech-stack.md](../../.ai/steering/tech-stack.md) ("Why REST/JSON for synchronous calls
and JSON events for asynchronous ones?", "Why RabbitMQ?", "Why a transactional outbox and an inbox table?").
Timeouts and failure results of every call are in the call table of
[call-timeouts/design.md §2](../../.ai/sdd/specs/call-timeouts/design.md); this page does not repeat them.

## Interactions

| Interaction | Mode | Why | Protocol | Covered by |
|---|---|---|---|---|
| Validator device (validator-sim) → ticketing `POST /validations` | **sync** | The passenger is at the gate: accept or reject (with reason) is needed before boarding | REST/JSON | [test_validation_api.py](../../apps/ticketing-service/tickets/tests/test_validation_api.py), [validator-sim tests](../../simulators/validator-sim/tests/test_validator_sim.py), live run below |
| Browser → core / ticketing / notification APIs (through nginx) | **sync** | The user waits for the page: sign-in, catalogue, purchase result, inbox | REST/JSON | [purchase.spec.ts](../../apps/web/tests/purchase.spec.ts), [nfr-001](nfr-001-distributed-architecture.md) |
| ticketing purchase → payment-sim | **sync** (one attempt) | The purchase answer depends on the payment outcome. An uncertain outcome is not waited for: 202 `PENDING` (OQ-01), completed later | REST/JSON | [test_payment_client.py](../../apps/ticketing-service/purchases/tests/test_payment_client.py), [test_nfr012_payment_timeouts.py](../../apps/ticketing-service/purchases/tests/test_nfr012_payment_timeouts.py) |
| disruption-sim → core staff disruptions API | **sync** | Staff (or the simulator acting as staff, A-02) need confirmation that the disruption was recorded | REST/JSON | [test_disruption_sim.py](../../simulators/disruption-sim/tests/test_disruption_sim.py), [test_disruption_simulator.py](../../apps/core-backend/disruptions/tests/test_disruption_simulator.py) |
| core → notification: disruption / schedule / trip changes | **async** | Core can proceed without the result; one change fans out to many subscribers; core must not depend on notification's availability (NFR-020/021) | outbox → relay → RabbitMQ `metro.events` → consumer | [test_fr093_propagation.py](../../apps/core-backend/disruptions/tests/test_fr093_propagation.py), [test_fr064_core_events_flow.py](../../apps/notification-service/notifications/tests/test_fr064_core_events_flow.py), [test_fr093_disruption_propagation.py](../../apps/notification-service/notifications/tests/test_fr093_disruption_propagation.py), [test_e2e_subscriptions_disruptions.py](../../apps/notification-service/notifications/tests/test_e2e_subscriptions_disruptions.py), [e2e-05](e2e-05-subscriptions-disruptions-notifications.md), [fr-093](fr-093-disruption-propagation.md), live run below |
| ticketing → notification: `TicketPurchased` | **async** | The purchase answer must not wait for the confirmation notification; notification may be down | outbox → relay → RabbitMQ → consumer | [test_outbox_rabbitmq.py](../../apps/ticketing-service/outbox/tests/test_outbox_rabbitmq.py), [test_purchase_relay_rabbitmq.py](../../apps/notification-service/notifications/tests/test_purchase_relay_rabbitmq.py), [test_ticket_purchased.py](../../apps/notification-service/notifications/tests/test_ticket_purchased.py), [nfr-001](nfr-001-distributed-architecture.md) |
| Notification consumer outage and recovery | **async** | Events wait in the durable queue and are processed once after recovery | RabbitMQ, inbox table | [test_e2e_outage_recovery.py](../../apps/notification-service/notifications/tests/test_e2e_outage_recovery.py), [e2e-06](e2e-06-notification-outage-recovery.md), live run below |
| ticketing → occupancy: `TicketValidated` | **async** | Occupancy is an estimate and must never delay validation (principle 5) | outbox → relay → RabbitMQ `metro.events` → `occupancy-service.events` | [test_ticket_validated_outbox.py](../../apps/ticketing-service/tickets/tests/test_ticket_validated_outbox.py), [check_event_contract.py](../../contracts/check_event_contract.py), [test_boarding_attribution.py](../../apps/occupancy-service/occupancy/tests/test_boarding_attribution.py), [test_idempotency.py](../../apps/occupancy-service/occupancy/tests/test_idempotency.py) |
| occupancy ↔ core: schedule ingestion & `core.trip.#` / `core.schedule.#` | **sync** (ingestion) + **async** (updates) | Initial timetable ingestion pulls published schedules on demand; ongoing schedule/trip updates propagate without blocking core | REST/JSON (`CoreScheduleClient`) + RabbitMQ `metro.events` | [test_capacity_and_estimates.py](../../apps/occupancy-service/occupancy/tests/test_capacity_and_estimates.py), [test_idempotency.py](../../apps/occupancy-service/occupancy/tests/test_idempotency.py) |
| ticketing / notification → core JWKS | — | Not a call today: the public key is read from a file | — | [call-timeouts design](../../.ai/sdd/specs/call-timeouts/design.md) |
| notification → Mailpit (SMTP) | — | Not a call today: the e-mail dispatcher only logs | — | same |

Each service's own database is not an inter-component interaction (principle 4).

## Synchronous flow: ticket validation

```mermaid
sequenceDiagram
  participant V as Validator device (validator-sim)
  participant T as ticketing-service API
  participant DB as ticketing DB
  V->>T: POST /api/ticketing/v1/validations (device token, ticketId, validatorId, usedAt)
  T->>DB: lock ticket row, decide, record attempt (+ outbox event), commit
  T-->>V: 200 {"result": "ACCEPTED" | "REJECTED", "reason"} — the gate opens or not
  Note over V,T: Failure boundary: ticketing or its DB unavailable -> the device gets an error or its<br/>10 s timeout and cannot validate; no partial validation is recorded (one transaction).
```

Caller: the validator device. Responder: ticketing-service. No consumer: the answer itself is the result. Failure
boundary: the HTTP call. If ticketing is down, the device knows at once (error or timeout) and nothing is half done.

## Asynchronous flow: disruption → notification

```mermaid
sequenceDiagram
  participant S as Staff (or disruption-sim)
  participant C as core-backend API
  participant CDB as core DB (outbox_event)
  participant R as core outbox relay
  participant MQ as RabbitMQ metro.events
  participant N as notification consumer
  participant NDB as notification DB (inbox)
  S->>C: POST /api/core/v1/staff/disruptions
  C->>CDB: disruption + audit + outbox event, one transaction
  C-->>S: 201 Created (does not wait for anything below)
  Note over S,C: Failure boundary: everything below can be down; staff still get 201.
  R->>CDB: claim PENDING events
  R->>MQ: publish (confirms, mandatory routing), then mark PUBLISHED
  MQ->>N: deliver (durable queue notification-service.events)
  N->>NDB: inbox_event dedupe, notification records, in-app inbox, commit, then ack
  Note over MQ,N: Consumer down -> the message waits in the queue; delivered once after restart.<br/>Relay or broker down -> the event stays PENDING in the outbox.
```

Caller: staff. Responder: core-backend. Publisher: core's outbox relay. Consumer: notification-service. Failure
boundary: the outbox. Everything after the core transaction can fail without the caller noticing; it is retried and
deduplicated instead.

## Live run (local MET-83 stack)

```bash
uv run tests/system/run_sync_async.py --out docs/testing/nfr-010-sync-async
```

The script builds and starts the MET-83 stack (its browser scenario passes first), then runs the flows below on the
healthy stack and tears it down. Raw results: [nfr-010-sync-async/results.json](nfr-010-sync-async/results.json)
(2026-12-08 02:59:38–03:00:05 UTC). Disruptions and the inbox are reached through the web app's nginx
(`/api/core`, `/api/notifications`).

| Step | Result |
|---|---|
| Validation 1 of a single-journey ticket | **200 `ACCEPTED` in 0.34 s** |
| Validation 2, same ticket | **200 `REJECTED` / `NO_JOURNEYS_LEFT` in 0.32 s** (a rejection is also an immediate answer) |
| Staff disruption on a line (consumer running) | core **201 in 0.064 s**; the subscribed passenger's inbox showed it **0.24 s** later (1 notification, `DISRUPTION` / `LINE`) |
| Notification consumer stopped, second disruption | core **201 in 0.065 s** (no slower); RabbitMQ queue `notification-service.events` held **1** message; inbox unchanged (0) |
| Consumer started again | notification in the inbox after **2.74 s**; still **exactly 1** after 5 more seconds |

Changes to the local test stack, for this run only (no production code changed):
- **core-relay service added.** The MET-83 Compose file had no outbox relay for core-backend, so core's disruption
  events never reached RabbitMQ there. A `core-relay` service was added (core image, `publish_outbox`, restart
  policy) and the runner starts it next to the ticketing relay.
- **Validation called in-process.** The validation is sent inside the ticketing-api container through the real URL,
  view, serializer, services and PostgreSQL, with the validator device authenticated in-process. The device-token
  check itself is covered by `test_validation_api.py`, because the token lives in a secrets file that the agent may
  not read (AGENTS.md).

## Limitations

- `deploy/stack/dev.yml` has no RabbitMQ, relays or notification consumer yet (MET-147), so the asynchronous flow was
  only run on the local MET-83 stack, not on the dev VM.
- The live validation was measured in-process, without the network hop and without the device-token check (see above).
- `TicketValidated` emission (`ticketing-service`) and consumption (`occupancy-service`) are now implemented on `main` and covered by component and contract tests, but `occupancy-service` is not wired into `tests/system/distributed-architecture.compose.yml` yet and the live MET-83 run was executed before it landed (on base `10b2e45`).
- The notification delay is measured by polling the inbox every 0.2 s, so values are accurate to about 0.2 s.
