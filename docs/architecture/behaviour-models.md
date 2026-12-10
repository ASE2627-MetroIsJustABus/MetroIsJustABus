# Behaviour models: interactions, states and failure behaviour (DES-02)

Interaction, state and failure-behaviour models of the implemented system (MET-170, base revision `115b9ae`).

Every diagram is drawn from the code on this branch:
- calls come from the URL routes and contracts;
- states and transitions come from the model enums and the service functions;
- events come from `packages/metro_common/metro_common/events/` and `contracts/events/`.

Where the code and a spec disagree, the diagram follows the code, and the difference is listed in
[§6](#6-code-versus-spec-differences). Parts that are not implemented are marked **Not implemented** or **Pending**.

Related documents (linked, not repeated):
- [component boundaries](../../.ai/sdd/specs/component-boundaries/design.md);
- [domain and data ownership](../../.ai/sdd/specs/domain-data-ownership/design.md);
- [conventions](../../.ai/steering/conventions.md) and [tech stack](../../.ai/steering/tech-stack.md);
- [nfr-010 sync/async](../testing/nfr-010-sync-async.md);
- [nfr-012 timeouts](../testing/nfr-012-timeouts.md);
- [NFR-030 decision](../decisions/nfr-030-ticket-validation-consistency.md).

## 1. Interaction models (sequence)

### 1.1 Consultation (browser → web → core)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser (apps/web)
    participant W as web (nginx)
    participant C as core-backend
    participant DB as core DB
    B->>W: GET /api/core/v1/lines, /stops/{id}/departures, /lines/{id}/schedule
    W->>C: proxy_pass core-api:8000, Host localhost, X-Correlation-Id passed through
    C->>DB: read lines, stops, schedule variants, trips, disruptions
    DB-->>C: rows
    C-->>W: 200 JSON (or 4xx/5xx error shape with correlationId)
    W-->>B: 200 JSON
    Note over W,C: nginx answers 503 DEPENDENCY_UNAVAILABLE itself when core is unreachable (proxy timeouts 2 s connect, 10 s read)
```

- **Code:** [`apps/web/nginx.conf`](../../apps/web/nginx.conf); core routes in
  [`network/api/urls.py`](../../apps/core-backend/network/api/urls.py) and
  [`schedules/api/urls.py`](../../apps/core-backend/schedules/api/urls.py); the departures board applies active
  disruptions (FR-010).
- **Contract:** no committed core OpenAPI file. The schema is served at `/api/core/v1/schema`
  ([NFR-011 record](../decisions/nfr-011-communication-protocols.md)).
- **Evidence:** [nfr-001](../testing/nfr-001-distributed-architecture.md) (browser flow),
  [nfr-012](../testing/nfr-012-timeouts.md) (nginx timeouts).

### 1.2 Purchase (browser → ticketing → payment-sim → ticket → outbox → relay → RabbitMQ → notification)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant T as ticketing-service
    participant TDB as ticketing DB
    participant P as payment-sim
    participant R as ticketing relay
    participant MQ as RabbitMQ metro.events
    participant N as notification consumer
    participant NDB as notification DB
    B->>T: POST /api/ticketing/v1/purchases, JWT, Idempotency-Key, X-Correlation-Id
    T->>TDB: look up (passenger_id, idempotency_key)
    alt key already used
        TDB-->>T: existing purchase
        T-->>B: stored response (201/422) or 202 PENDING, or 409 IDEMPOTENCY_KEY_REUSED
    else new key
        T->>TDB: tx 1: INSERT Purchase PENDING (unique passenger_id + key)
        T->>P: POST payment, idempotency key = purchase.id, Bearer service token (one attempt, outside any tx)
        alt APPROVED
            P-->>T: 200 approved, paymentId
            T->>TDB: tx 2 finalize_approved: lock purchase, INSERT Ticket ISSUED + TicketStateChange + OutboxEvent PENDING, Purchase COMPLETED
            T-->>B: 201 with ticket
        else DECLINED
            P-->>T: 200 declined
            T->>TDB: tx 2 finalize_declined: Purchase FAILED (no ticket, no event)
            T-->>B: 422 PAYMENT_DECLINED
        else timeout or error (outcome unknown)
            T->>TDB: _schedule_retry: stays PENDING, next_attempt_at set
            T-->>B: 202 PENDING (reconciler completes it, section 3.1)
        end
    end
    R->>TDB: select_for_update(skip_locked) PENDING rows
    R->>MQ: publish TicketPurchased, routing key ticketing.ticket.purchased, persistent, confirms, mandatory
    MQ-->>R: confirm
    R->>TDB: OutboxEvent PUBLISHED
    MQ->>N: deliver to notification-service.events
    N->>NDB: one tx: InboxEvent (unique eventId) + InboxNotification + NotificationRecord DELIVERED
    N-->>MQ: ack after commit
```

- **Code:** [`purchases/services.py`](../../apps/ticketing-service/purchases/services.py) (`create_purchase`,
  `finalize_approved`, `finalize_declined`, `_schedule_retry`, `reconcile_purchase`);
  [`purchases/clients.py`](../../apps/ticketing-service/purchases/clients.py);
  [`outbox/publisher.py`](../../apps/ticketing-service/outbox/publisher.py); notification
  [`events/ticket_purchased.py`](../../apps/notification-service/notifications/events/ticket_purchased.py),
  [`events/consumer.py`](../../apps/notification-service/notifications/events/consumer.py).
- **Contracts:** [ticketing OpenAPI](../../contracts/openapi/ticketing.v1.json),
  [payment-sim OpenAPI](../../contracts/openapi/payment-sim.v1.json),
  [TicketPurchased schema](../../contracts/events/ticket-purchased.v1.schema.json),
  [AsyncAPI](../../contracts/events/ticketing.asyncapi.v1.json).
- **Spec:** [ticket-purchase design §6](../../.ai/sdd/specs/ticket-purchase/design.md).
- **Evidence:** [nfr-012](../testing/nfr-012-timeouts.md); [nfr-015-consistency](../testing/nfr-015-consistency.md) (live run).

### 1.3 Validation (validator → ticketing, row lock, TicketValidated)

```mermaid
sequenceDiagram
    autonumber
    participant V as validator-sim / device
    participant T as ticketing-service
    participant TDB as ticketing DB
    participant R as ticketing relay
    participant MQ as RabbitMQ metro.events
    V->>T: POST /api/ticketing/v1/validations {ticketId, validatorId, usedAt}, Bearer validator token, optional Idempotency-Key
    T->>TDB: require_active_validator, derive stop from validator
    opt Idempotency-Key present
        T->>TDB: find (validator, key)
        TDB-->>T: existing attempt -> replay outcome, or 409 if payload hash differs
    end
    T->>TDB: BEGIN, SELECT ticket FOR UPDATE (get_ticket_for_validation)
    T->>T: evaluate_ticket_validity: unknown, cancelled, expired, no journeys left, invalid context, else ACCEPTED
    T->>TDB: INSERT ValidationAttempt (ACCEPTED or REJECTED + reason)
    opt ACCEPTED
        T->>TDB: decrement journeys, set activated_at / valid_until, status ACTIVE or USED_UP, TicketStateChange
        T->>TDB: INSERT OutboxEvent TicketValidated (no ticketId or passengerId)
    end
    T->>TDB: COMMIT
    T-->>V: 200 {result, reason, attemptId, stopId, ...} (a rejection is a normal 200 outcome)
    R->>MQ: publish TicketValidated, routing key ticketing.ticket.validated
```

- **Code:** [`tickets/services.py`](../../apps/ticketing-service/tickets/services.py) (`accept_validation_request`,
  `process_validation_transaction`, `apply_successful_validation_state`);
  [`tickets/validity.py`](../../apps/ticketing-service/tickets/validity.py) (`evaluate_ticket_validity`, precedence
  order); [`tickets/selectors.py`](../../apps/ticketing-service/tickets/selectors.py) (row lock).
- **Contracts:** [ticketing OpenAPI](../../contracts/openapi/ticketing.v1.json),
  [TicketValidated schema](../../contracts/events/ticket-validated.v1.schema.json).
- **Spec and decisions:** [ticket-validation design](../../.ai/sdd/specs/ticket-validation/design.md);
  [FR-041 decision table](../decisions/fr-041-ticket-validity-decision-table.md);
  [A-05/A-13 input context](../decisions/a05-a13-validation-input-context.md).
- **Evidence:** [NFR-030 decision](../decisions/nfr-030-ticket-validation-consistency.md), `test_validation_api.py`.

### 1.4 Boarding attribution (TicketValidated → occupancy)

```mermaid
sequenceDiagram
    autonumber
    participant MQ as RabbitMQ metro.events
    participant O as occupancy consumer
    participant ODB as occupancy DB
    MQ->>O: TicketValidated on occupancy-service.events (bindings ticketing.ticket.validated, core.trip.#, core.schedule.#)
    O->>ODB: BoardingObservation with this eventId exists?
    alt duplicate
        ODB-->>O: existing observation -> result DUPLICATE, no new effect
    else new event
        O->>ODB: BEGIN, InboxEvent(eventId)
        O->>ODB: select candidate departures at the stop around validatedAt
        alt no candidate
            O->>ODB: BoardingObservation UNATTRIBUTED
        else candidates
            O->>ODB: BoardingObservation + BoardingAttribution shares (single departure, HISTORICAL_DEMAND weights or EQUAL_SHARE)
            O->>ODB: lock and recalculate each affected trip estimate (deterministic order)
        end
        O->>ODB: COMMIT
    end
    O-->>MQ: ack after commit (transient error: bounded TTL retry queues, then DLQ)
```

- **Code:** occupancy [`events/handler.py`](../../apps/occupancy-service/occupancy/events/handler.py),
  [`services.py`](../../apps/occupancy-service/occupancy/services.py) (`attribute_boarding_event`,
  `recalculate_trip_occupancy_estimate`), [`events/consumer.py`](../../apps/occupancy-service/occupancy/events/consumer.py).
- **Decision:** [A-03 boarding attribution](../../.ai/steering/decisions/A-03-boarding-attribution.md).
- **Spec:** [occupancy](../../.ai/sdd/specs/occupancy/requirements.md).
- **Evidence:** occupancy `test_idempotency.py`, `test_boarding_attribution.py`.

### 1.5 Disruption → notification (staff → core → outbox → relay → notification)

```mermaid
sequenceDiagram
    autonumber
    participant S as Staff / disruption-sim
    participant C as core-backend
    participant CDB as core DB
    participant CR as core relay
    participant MQ as RabbitMQ metro.events
    participant N as notification consumer
    participant NDB as notification DB
    S->>C: POST /api/core/v1/staff/disruptions (JWT staff)
    C->>CDB: one tx: Disruption (PLANNED if effectiveFrom is in the future, else ACTIVE) + scope + history + OutboxEvent DisruptionCreated (+ Trip* for impacted trips)
    C-->>S: 201
    CR->>MQ: publish core.disruption.created (and core.trip.*)
    MQ->>N: deliver to notification-service.events
    N->>NDB: InboxEvent(eventId), expand affected entities, match subscriptions and preferences valid at event time
    loop each affected passenger and channel
        N->>NDB: NotificationRecord (event, passenger, channel): DELIVERED is skipped, else attempt and mark DELIVERED or FAILED
    end
    N-->>MQ: ack after commit
```

- **Code:** core [`disruptions/services.py`](../../apps/core-backend/disruptions/services.py) (`register_disruption`,
  `update_disruption`, `extend_disruption`, `close_disruption`), [`disruptions/events.py`](../../apps/core-backend/disruptions/events.py)
  (`emit_disruption_events`), [`outbox/`](../../apps/core-backend/outbox/); notification
  [`notifications/services.py`](../../apps/notification-service/notifications/services.py) (`process_relevant_change`).
- **Events:** [`metro_common/events/core.py`](../../packages/metro_common/metro_common/events/core.py)
  (DisruptionCreated/Updated/Closed, TripDelayed/Cancelled/Diverted/Restored, ScheduleChanged). There is no committed
  schema file for them (gap in the NFR-011 record).
- **Evidence:** [nfr-010 live run](../testing/nfr-010-sync-async.md),
  [e2e-06](../testing/e2e-06-notification-outage-recovery.md).

## 2. State models

### 2.1 Purchase (`purchases.Purchase.Status`)

```mermaid
stateDiagram-v2
    [*] --> PENDING: create_purchase (tx 1)
    PENDING --> COMPLETED: finalize_approved (ticket + event, response 201)
    PENDING --> FAILED: finalize_declined (no ticket, response 422)
    PENDING --> PENDING: payment unknown, _schedule_retry (next_attempt_at, attempts)
    COMPLETED --> [*]
    FAILED --> [*]
```

`finalize_*` lock the row and act only on `PENDING`, so a second finalizer is a no-op. The reconciler never moves a
purchase to `FAILED` for an uncertain outcome; only a decline does (`test_still_uncertain_stays_pending...`).

### 2.2 Ticket (`tickets.Ticket.Status`, journeys and validity)

```mermaid
stateDiagram-v2
    [*] --> ISSUED: finalize_approved (record_ticket_issuance)
    ISSUED --> ACTIVE: accepted validation, journeys left or unlimited
    ISSUED --> USED_UP: accepted validation of the last journey
    ACTIVE --> ACTIVE: accepted validation (remaining_journeys - 1)
    ACTIVE --> USED_UP: accepted validation, remaining_journeys reaches 0
    ISSUED --> EXPIRED: expire_ticket (not called by any code path)
    ACTIVE --> EXPIRED: expire_ticket (not called by any code path)
    ISSUED --> CANCELLED: cancel_ticket (not called by any code path)
    ACTIVE --> CANCELLED: cancel_ticket (not called by any code path)
    USED_UP --> [*]
    EXPIRED --> [*]
    CANCELLED --> [*]
```

- **Allowed transitions:** `ALLOWED_TRANSITIONS` in [`tickets/lifecycle.py`](../../apps/ticketing-service/tickets/lifecycle.py).
  Every change appends a `TicketStateChange` (reason `PURCHASE`, `VALIDATION`, `EXPIRY` or `CANCELLATION`).
- **Journeys:** `remaining_journeys` starts from `terms_snapshot.journeys` (null means unlimited) and is decremented
  by each accepted validation.
- **Validity:** set on the first accepted validation: `activated_at`, and
  `valid_until = min(activation + period_minutes, terms.expires_at)`.
- **Expiry and cancellation are not implemented as transitions:**
  - Expiry is **computed at validation time** (`is_ticket_expired`): an expired ticket gets `REJECTED / EXPIRED`
    while its stored status stays `ISSUED` or `ACTIVE`.
  - No job, endpoint or command calls `expire_ticket` or `cancel_ticket`.

### 2.3 Disruption (`disruptions.Disruption.Status`, stored and effective)

```mermaid
stateDiagram-v2
    [*] --> PLANNED: register, effectiveFrom later than now
    [*] --> ACTIVE: register, effectiveFrom now or earlier
    PLANNED --> ACTIVE: update or extend when effectiveFrom has passed (stored status rewritten)
    ACTIVE --> PLANNED: update moves effectiveFrom into the future
    PLANNED --> CLOSED: close_disruption
    ACTIVE --> CLOSED: close_disruption
    CLOSED --> [*]
```

- **Stored status** (above) changes only on a staff write. Once CLOSED, a disruption cannot be updated or extended
  (`DisruptionAlreadyClosedError`).
- **Effective status** is computed on every read by `resolve_disruption_status`
  ([`disruptions/selectors.py`](../../apps/core-backend/disruptions/selectors.py)):
  1. stored CLOSED gives CLOSED;
  2. otherwise, now earlier than `effective_from` gives PLANNED;
  3. otherwise, `effective_to` set and now at or after it gives CLOSED;
  4. otherwise ACTIVE.

  So a disruption **becomes active or ends with time without any write**, and no event is published at that moment.
- **Period:** the constraint `effective_to > effective_from` (`ck_disruptions_effective_period_valid`); `extend`
  needs an existing end and a later one; an open end (`effective_to` null) is allowed. Each write bumps `version` and
  appends a `DisruptionChange`.
- **Events per write:** `register` → DisruptionCreated, `update`/`extend` → DisruptionUpdated, `close` →
  DisruptionClosed, plus Trip\* for impacted trips (`emit_disruption_events`).

### 2.4 OutboxEvent (`outbox.OutboxEvent.Status`, core and ticketing)

```mermaid
stateDiagram-v2
    [*] --> PENDING: enqueue, in the same tx as the state change
    PENDING --> PENDING: publish failed, unconfirmed or unroutable (attempts + 1)
    PENDING --> PUBLISHED: broker confirm, no return
    PUBLISHED --> [*]
```

Relays claim rows with `select_for_update(skip_locked=True)`, so several relays never publish the same row at once.
A republished event keeps its `event_id`.

### 2.5 NotificationRecord (`notifications.DeliveryStatus`)

```mermaid
stateDiagram-v2
    [*] --> PENDING: get_or_create (event, passenger, channel), attempts 0
    PENDING --> DELIVERED: dispatch succeeded
    PENDING --> FAILED: dispatch raised
    FAILED --> DELIVERED: redelivery retries the channel, attempts + 1
    FAILED --> FAILED: retry failed again
    DELIVERED --> [*]
```

- **Uniqueness:** `(event_id, passenger_id, channel)` is unique, and a `DELIVERED` record is skipped on redelivery
  (FR-066).
- **Purchase confirmations:** `TicketPurchased` creates its record directly as `DELIVERED` in the inbox transaction
  (`handle_ticket_purchased`).

## 3. Failure behaviour

### 3.1 Lost response, retried with the same Idempotency-Key

```mermaid
sequenceDiagram
    autonumber
    participant Cl as Client (browser / validator)
    participant T as ticketing-service
    participant TDB as ticketing DB
    Cl->>T: POST /purchases (or /validations), Idempotency-Key K
    T->>TDB: commit outcome (purchase row / ValidationAttempt with payload_hash)
    T--xCl: response lost (timeout, connection drop)
    Cl->>T: same request, same key K
    T->>TDB: find by (passenger, K) or (validator, K)
    alt same payload (fingerprint / payload_hash)
        T-->>Cl: stored outcome, no second ticket, charge, journey or event
    else different payload
        T-->>Cl: 409 IDEMPOTENCY_KEY_REUSED, nothing changed
    end
```

- **Purchase:**
  - Key scope is per passenger; the key never expires (N-10).
  - A pending purchase replays `202`. The reconciler replays the **payment** with the purchase id as key, so it is
    charged once (`test_as07_approved_but_response_lost_is_replayed_with_the_same_key_and_charged_once`).
- **Validation:**
  - Key scope is per validator; the key is **optional** in code.
  - `compute_validation_payload_hash` hashes `ticketId` only (excluding `usedAt` and `validatorId`, fixed in MET-195 /
    TV-AC-10b), so a retry with the same key and `ticketId` replays the first result even if `usedAt` advances, while
    a different `ticketId` returns `409 IDEMPOTENCY_KEY_REUSED`.
- **Evidence:**
  - `test_retry_after_simulated_timeout_replays_single_record_and_distinguishes_new_use`;
  - `test_retry_with_the_same_key_and_a_later_device_time_replays_the_first_result` and
    `test_validation_idempotency_hash.py`;
  - `test_client_retry_with_the_same_key_replays_pending_without_calling_payment_sim_again`;
  - [NFR-013 retry safety](../testing/nfr-013-retry-safety.md).

### 3.2 Two distinct concurrent uses of a ticket's last journey

```mermaid
sequenceDiagram
    autonumber
    participant V1 as Validator 1 (key K1)
    participant V2 as Validator 2 (key K2)
    participant T as ticketing-service
    participant TDB as ticketing DB
    par same moment
        V1->>T: POST /validations ticket X (1 journey left)
    and
        V2->>T: POST /validations ticket X
    end
    T->>TDB: request 1: SELECT ticket X FOR UPDATE (gets the lock)
    T->>TDB: request 2: SELECT ticket X FOR UPDATE (waits)
    T->>TDB: request 1: ACCEPTED, remaining 0, USED_UP, TicketValidated in outbox, COMMIT
    T-->>V1: 200 ACCEPTED
    TDB-->>T: request 2 gets the lock, reads remaining 0
    T->>TDB: request 2: ValidationAttempt REJECTED NO_JOURNEYS_LEFT, COMMIT
    T-->>V2: 200 REJECTED NO_JOURNEYS_LEFT
```

The database constraint `ck_tickets_remaining_journeys_non_negative` is the backstop. Evidence:
`test_concurrent_distinct_validations_on_single_remaining_journey_allow_at_most_one`,
`test_nfr030_concurrent_final_journey_uses_reconcile_strongly_consistent`
([NFR-030 decision](../decisions/nfr-030-ticket-validation-consistency.md)).

### 3.3 Notification outage and recovery

```mermaid
sequenceDiagram
    autonumber
    participant Prod as ticketing or core relay
    participant MQ as RabbitMQ (durable queue notification-service.events)
    participant N as notification consumer
    participant NDB as notification DB
    Note over N: consumer stopped or crashed
    Prod->>MQ: publish event (confirmed), the producer is not affected
    Note over MQ: message waits in the durable queue
    Note over N: consumer restarts (restart policy or operator)
    MQ->>N: deliver
    N->>NDB: InboxEvent + effects in one tx
    N-->>MQ: ack
    opt committed but ack lost (crash between commit and ack)
        MQ->>N: redeliver
        N->>NDB: InboxEvent exists -> already_processed, no second effect
        N-->>MQ: ack
    end
```

- **Exactly one effect:** guaranteed by the unique `InboxEvent.event_id` and the ack after commit.
- **Failure inside handling, before the commit:**
  - The transaction is rolled back, and the consumer **nacks without requeue**, so the message goes to
    `notification-service.events.dlq`.
  - Nothing retries it automatically, and there is no replay command (§6).
- **Evidence:**
  - [e2e-06 outage and recovery](../testing/e2e-06-notification-outage-recovery.md);
  - [nfr-010 live run](../testing/nfr-010-sync-async.md): consumer stopped, then delivered once after restart;
  - [nfr-015-consistency](../testing/nfr-015-consistency.md) live run (b).

### 3.4 Failed deployment recovery

```mermaid
sequenceDiagram
    autonumber
    participant GH as GitHub Actions deploy-dev (self-hosted, dev)
    participant SW as Docker Swarm (stack metro)
    participant J as ticketing migrate job
    GH->>SW: docker pull ghcr images for the new sha
    GH->>SW: check-dev-environment.sh pre (Swarm manager, external secrets, images)
    alt pre-check fails
        GH-->>GH: job fails before migrations or stack deploy
    else pre-check passes
        GH->>SW: check metro_default network and metro_ticketing-db exist, else fail (first deploy is manual)
        GH->>J: docker service create --mode replicated-job ... migrate --noinput (new image)
        alt migration fails or times out (300 s)
            J-->>GH: Failed / timeout
            GH-->>GH: job fails, stack deploy is skipped, the old version keeps running
        else migration completes
            GH->>SW: docker stack deploy --resolve-image never -c deploy/stack/dev.yml metro
            alt a service update fails within monitor 30 s
                SW->>SW: update_config failure_action rollback (that service returns to its previous task spec)
            end
            GH->>SW: check-dev-environment.sh post (replicas, no rollback/updating, /health/ready 200 within 300 s)
        end
    end
    GH->>SW: prune images, containers, build cache older than 24 h (always)
```

- **Exists:**
  - Pre-deploy check (`scripts/deploy/check-dev-environment.sh pre`) fails before touching the stack if the Swarm
    manager, external secrets or images for the target SHA are missing.
  - The `ticketing-service` migration job runs before the update; on failure or timeout, the stack is not deployed.
  - There is a per-service automatic rollback (`failure_action: rollback`, `monitor: 30s`), with `start-first`
    ordering for the APIs and `web`, and `stop-first` for `payment-sim`, `rabbitmq` and worker roles.
  - `core-backend`, `notification-service`, `occupancy-service` and `payment-sim` run `migrate --noinput` before
    gunicorn in their start command. A failing migration or startup there makes that task fail, and Swarm rolls the
    service back.
  - Post-deploy check (`scripts/deploy/check-dev-environment.sh post`, MET-147) waits up to 300 s for desired replicas,
    no in-progress or rolled-back update, no unhealthy/starting tasks, and `200` on `/health/ready` for all HTTP
    services and `web`, failing the job otherwise.
  - Source: [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) `deploy-dev`,
    [`deploy/stack/dev.yml`](../../deploy/stack/dev.yml),
    [`scripts/deploy/check-dev-environment.sh`](../../scripts/deploy/check-dev-environment.sh) and
    [dev-environment](../deploy/dev-environment.md).
- **Gaps / open:**
  - Only `ticketing-service` runs migrations in a pre-deploy job; the other four Django DB services migrate at
    container start-up rather than in a separate pipeline step.
  - There is no automatic stack-wide rollback (only per-service rollback on update failure), and migrations are never
    reversed (expand/contract).

## 4. Identities

| Identity | Created by | Stored in | Scope | Used for |
|---|---|---|---|---|
| `eventId` | The producer at enqueue: uuid5 of a stable key (`TicketPurchased:<purchase id>`, `TicketValidated:<attempt id>`, a core event key) | `OutboxEvent.event_id` (unique, producer); `InboxEvent.event_id` (unique, consumer); occupancy `BoardingObservation.event_id`; `NotificationRecord.event_id` | Global per event; identical on republish | Deduplication of redelivery (NFR-013) |
| `correlationId` / `X-Correlation-Id` | The first service a request reaches (`CorrelationIdMiddleware`), from the header or a new UUIDv4 | Response header; error bodies; `Purchase.correlation_id`; `TicketStateChange.correlation_id`; envelope `correlationId`; `InboxEvent.correlation_id`; every log line | One request and everything it causes, across HTTP and events (not logged by payment-sim) | Diagnosis only (NFR-070), never deduplication |
| `Idempotency-Key` (purchase) | The client (browser) | `Purchase.idempotency_key`, unique with `passenger_id` | Per passenger; never expires | Lost-response retry of a purchase |
| Payment idempotency key | ticketing: the purchase id | payment-sim `Payment.idempotency_key` (unique) | Global in payment-sim | One charge per purchase, reconciler replays |
| `Idempotency-Key` (validation), the validation request id | The validator device (optional) | `ValidationAttempt.idempotency_key` + `payload_hash`, unique with `validator` when present | Per validator device | Lost-response retry of a validation |

## 5. Consistency boundaries

| Boundary | Inside one database transaction | Across components |
|---|---|---|
| Purchase | purchase row (tx 1); ticket + state change + outbox + purchase COMPLETED (tx 2) | payment (idempotent key, reconciliation); TicketPurchased (outbox → inbox) |
| Validation | attempt + journey decrement + state change + outbox, with the ticket row locked | TicketValidated → occupancy (inbox, retries) |
| Staff change | disruption, scope, history and outbox | Disruption\*/Trip\* → notification and occupancy (inbox) |
| Notification | inbox event + inbox notification + records | none |

The reasons for this choice over a distributed transaction or a saga are in
[nfr-015-consistency](../testing/nfr-015-consistency.md) and
[tech-stack.md](../../.ai/steering/tech-stack.md), "Why a transactional outbox and an inbox table?".

## 6. Code versus spec differences

| # | Topic | Spec says | Code does | Where |
|---|---|---|---|---|
| 1 | Validation idempotency key | TV-REQ-01: a request is sent "with an idempotency key" | The key is optional; without it there is no deduplication | `tickets/api/views.py` (`extract_optional_idempotency_key`) |
| 2 | Ticket expiry and cancellation | FR-035 lifecycle includes EXPIRED and CANCELLED | Transitions exist (`expire_ticket`, `cancel_ticket`) but nothing calls them; expiry only rejects at validation | `tickets/lifecycle.py`, `tickets/validity.py` |
| 3 | Disruption status over time | FR-094: status follows the operating period | The stored status changes only on writes; the effective status is computed on read; no event when a period starts or ends | `disruptions/selectors.py` |
| 4 | Notification consumption failures | tech-stack.md: retries and a dead-letter queue (NFR-016) | Any exception is nacked straight to the DLQ: no retry, no replay command (occupancy has retry queues) | `notifications/events/consumer.py` |
| 5 | Errors while a dependency is down | conventions.md: 503 for an unavailable dependency | `GET /ticket-types` with the database down answered `500 INTERNAL_ERROR` (MET-127 live run) | ticketing error handling |
| 6 | Append-only ticket history | FR-035: append-only `TicketStateChange` | Database-level UPDATE/DELETE blocking is "task T-04, not done yet" (model docstring) | `tickets/models.py` |

## 7. Open issues

- **Alternatives:** recorded in the [NFR-011 decision record](../decisions/nfr-011-communication-protocols.md)
  (communication) and [nfr-015-consistency](../testing/nfr-015-consistency.md) (consistency); this page chooses nothing
  new.
- **Not implemented:** ticket expiry and cancellation flows; an event when a disruption period starts or ends;
  notification retry and DLQ replay; pre-deploy migration jobs for services other than `ticketing-service` and
  automatic stack-wide rollback in `deploy-dev`.
- **Defects to fix in code:** the 500 instead of 503 during a database outage ([MET-127 finding](../testing/nfr-072-failure-detection.md))
  and `payment-sim` not logging `correlationId`.
