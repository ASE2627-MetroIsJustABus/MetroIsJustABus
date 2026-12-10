# Decision Record: Communication Mechanisms, Protocols and Data Formats (`NFR-011`)

- **Date:** 2026-12-08
- **Related Linear Issue:** `MET-90` (`NFR-011`)
- **Scope:** every interaction between components (not a service's access to its own database, principle 4)
- **Sources (linked, not repeated):**
  - [tech-stack.md](../../.ai/steering/tech-stack.md), "Architectural Decisions";
  - [conventions.md](../../.ai/steering/conventions.md), "API", "Calls between components", "Events";
  - [component-boundaries design §5](../../.ai/sdd/specs/component-boundaries/design.md);
  - [call-timeouts design](../../.ai/sdd/specs/call-timeouts/design.md) (MET-91);
  - [service-auth design](../../.ai/sdd/specs/service-auth/design.md) (MET-116);
  - [nfr-010-sync-async.md](../testing/nfr-010-sync-async.md) (MET-89, why each interaction is sync or async);
  - [contracts/README.md](../../contracts/README.md) (MET-88).
- **Verification:** `tests/architecture/test_nfr011_contract_coverage.py` (`@pytest.mark.req("NFR-011")`). Every
  contract file under `contracts/openapi` and `contracts/events` appears in the interaction table below, and every
  contract path in the table exists.

Rule for this record: a reason is quoted or paraphrased from a source above. Where the repository considers no
alternative, or gives no reason, this record says **not recorded**. The project statement and requirements fix no
technologies, so every choice is a team decision ([tech-stack.md](../../.ai/steering/tech-stack.md), status line).

Team constraint recorded once, for all decisions: "All backend services share one stack, so a team of five and the
AI agents work with one set of conventions" ([tech-stack.md](../../.ai/steering/tech-stack.md), "Services"). The
stack is Python, Django and DRF for every backend. No source records the team's skills or time budget as a reason
for a specific protocol choice: **not recorded**.

## 1. Decisions

### 1.1 Synchronous protocol: REST with JSON over HTTP

- **Decision:**
  - REST endpoints under `/api/{service}/v1/{resource}`, JSON bodies, and one error shape
    `{"error": {"code", "message", "correlationId"}}` ([conventions.md](../../.ai/steering/conventions.md), "API").
  - Used where the caller needs an immediate answer: validation, purchase, consultation, payment.
- **Why:** "Purchase, validation and consultation need an immediate answer, and REST with OpenAPI is simple to test,
  document and consume from a browser or validator (NFR-010)" ([tech-stack.md](../../.ai/steering/tech-stack.md)).
- **Alternatives:**
  - gRPC and GraphQL: no source in the repository considers them, so the reason they were not chosen is **not
    recorded**.
  - Synchronous downstream fan-out was considered and rejected: "Fan-out couples outages"
    ([component-boundaries §5](../../.ai/sdd/specs/component-boundaries/design.md)).
- **Interoperability:**
  - The browser calls the APIs through the web app's nginx proxy (`apps/web/nginx.conf`).
  - validator-sim and disruption-sim are Python CLIs using httpx.
  - ticketing calls payment-sim through one shared client wrapper.
  - All of them speak plain HTTP and JSON, with no generated stubs.
- **Failure handling:**
  - Every call has a timeout (connect 1 s, read 3 s, from the shared wrapper). Only idempotent calls are retried,
    at most 3 times.
  - The failure results are defined per call ([call-timeouts design](../../.ai/sdd/specs/call-timeouts/design.md)).
    For example, an uncertain payment gives `202 PENDING`, completed by the reconciler, and a missing dependency
    gives `503 DEPENDENCY_UNAVAILABLE`.
- **Consistency:** a synchronous call never spans two databases in one transaction. The one call whose outcome can be
  unknown (payment) is made idempotent by key and reconciled
  ([nfr-015-consistency.md](../testing/nfr-015-consistency.md), MET-94; on its branch until merged).

### 1.2 Asynchronous mechanism: RabbitMQ, one durable topic exchange

- **Decision:**
  - One durable topic exchange, `metro.events`, with routing keys `{service}.{entity}.{action}`.
  - Durable queues per consumer, with retry and dead-letter queues.
  - Persistent messages with publisher confirms and mandatory routing.
  - Published through a transactional outbox and consumed through an inbox
    ([conventions.md](../../.ai/steering/conventions.md), "Events").
- **Why:**
  - The requirements need retries and a dead-letter queue (NFR-016), durable events that survive a consumer outage
    (NFR-021), and consumers that tolerate duplicates and reordering (NFR-014).
  - RabbitMQ provides dead-letter exchanges, durable queues, a management UI and a Prometheus endpoint with queue
    depth (NFR-071).
  - Source: [tech-stack.md](../../.ai/steering/tech-stack.md), "Why RabbitMQ?".
- **Alternatives:**
  - **Kafka:** rejected. It "would add operational weight this system's volume does not justify"
    ([tech-stack.md](../../.ai/steering/tech-stack.md)), and "adds operational scope without an established
    requirement" ([component-boundaries §5](../../.ai/sdd/specs/component-boundaries/design.md)).
  - **Celery:** not used. It "would add its own broker topology and task semantics on top of the RabbitMQ design"
    ([tech-stack.md](../../.ai/steering/tech-stack.md), "Why Celery is not used").
  - **Redis streams:** not considered as a broker. tech-stack.md rejects Redis only as a cache ("No requirement needs
    one … Every extra stateful component is another failure mode to test"). A reason against it as a broker is **not
    recorded**.
  - **HTTP webhooks or polling between services:** **not recorded**. (Polling appears only in the web UI, for a
    pending purchase: ticket-purchase task T-30.)
- **Interoperability:** AMQP 0-9-1 through pika, from Python producers and consumers. No browser or simulator
  consumes events.
- **Failure handling:**
  - Publisher confirms and mandatory routing: an unconfirmed or unroutable event stays `PENDING` and is republished
    with the same `event_id`.
  - Durable queues keep events while a consumer is down.
  - occupancy uses bounded TTL retry queues and a DLQ.
  - notification nacks failures to its DLQ: no automatic retry (gap in
    [nfr-015-consistency.md](../testing/nfr-015-consistency.md)).
- **Consistency:**
  - Outbox in the producer's transaction; inbox with a unique `event_id` in the consumer's transaction; ack after
    commit.
  - "Publishing straight to the broker after a database commit can lose an event"
    ([tech-stack.md](../../.ai/steering/tech-stack.md), "Why a transactional outbox and an inbox table?").
  - Direct publish after commit was considered and rejected: "post-commit publishing risks event loss"
    ([component-boundaries §5](../../.ai/sdd/specs/component-boundaries/design.md)).
- **Why a topic exchange** rather than direct or fanout: the reason is **not recorded**. Routing keys let a consumer
  bind patterns: occupancy binds `core.trip.#` and `core.schedule.#` ([nfr-010-sync-async.md](../testing/nfr-010-sync-async.md)).

### 1.3 Message format and schema: JSON with a common envelope, schemas generated from Pydantic models

- **Decision:**
  - Every event is JSON with the envelope `eventId` (UUID), `type`, `version`, `producer`, `occurredAt` (UTC),
    `correlationId` and `payload`.
  - Payloads carry what consumers need, without calling back.
  - The Pydantic models in `packages/metro_common/metro_common/events/` are the source. `contracts/generate_events.py`
    generates the JSON Schema and AsyncAPI files, which are committed and checked for drift.
  - Source: [conventions.md](../../.ai/steering/conventions.md), "Events"; [tech-stack.md](../../.ai/steering/tech-stack.md).
- **Why:** this is the same reasoning as 1.1 (JSON everywhere), plus code-first contracts (1.4). **Not recorded**:
  any comparison with binary formats.
- **Alternatives:** Avro and Protobuf (with a schema registry) are not considered in any source: **not recorded**.
- **Interoperability:**
  - Any JSON-capable consumer can read events.
  - The runtime validator in notification-service is checked against the committed schema
    (`test_runtime_validator_matches_committed_purchase_contract`).
  - `contracts/validate_events.py` and `validate_asyncapi.py` validate the examples.
- **Failure handling:**
  - Invalid or unsupported events (wrong `version`, `producer`, `type` or types) are rejected before deduplication and
    dead-lettered (notification tests `test_invalid_or_unsupported_purchase_goes_to_existing_dlq_policy`,
    `test_invalid_replay_is_validated_before_inbox_deduplication`).
  - Unknown fields are tolerated ([contracts/README.md](../../contracts/README.md)).
- **Consistency:** a deterministic `eventId` (uuid5 of the purchase or validation attempt) means a republish carries
  the same id, so consumers deduplicate (NFR-013).
- **Gap:** core's events are Pydantic models (`metro_common/events/core.py`: Disruption\*, Trip\*, ScheduleChanged,
  NetworkChanged), but no JSON Schema or AsyncAPI file for them is committed under `contracts/events`.

### 1.4 API contract format: OpenAPI generated with drf-spectacular

- **Decision:**
  - "DRF serializers and views define the HTTP contracts … drf-spectacular generates the OpenAPI files … and both are
    committed. The pipeline fails if a committed contract differs from its generated form"
    ([tech-stack.md](../../.ai/steering/tech-stack.md), "Why code-first contracts with a drift check?").
  - Generator: [`contracts/generate_openapi.py`](../../contracts/generate_openapi.py). CI job `contracts`, plus the
    deployed checks in [`contracts/deployed/`](../../contracts/deployed/README.md) (NFR-083).
- **Alternatives:**
  - Hand-written, contract-first OpenAPI: a reason against it is **not recorded**. The recorded reasoning is that
    code-first generation with a drift check keeps the contract and the code from diverging.
- **Interoperability:** OpenAPI 3 documents. The web app uses `openapi-fetch` (`apps/web/src/api/`).
- **Failure handling:** a contract change that breaks a consumer is caught by the drift check and by the deployed gate,
  which rejects incompatible candidates before promotion (NFR-083).
- **Gap:**
  - core-backend and notification-service serve their schema at runtime (`/api/core/v1/schema`,
    `/api/notifications/v1/schema`), and `generate_openapi.py` knows both services.
  - But no committed `contracts/openapi/core.v1.json` or `notification.v1.json` exists, so their interactions have
    no committed contract file (table below).

### 1.5 Versioning

- **Decision:**
  - **HTTP:** the major version is in the URL (`/v1`). Additive, backward-compatible changes stay in `v1`. A breaking
    change needs `v2`, served alongside `v1` until all supported consumers have migrated
    ([conventions.md](../../.ai/steering/conventions.md), "API").
  - **Events:** the envelope `version` field identifies the schema, and the type and routing key name the event.
    "Within a version, changes are additive and consumers ignore unknown fields. A breaking change is a new
    `version`, published alongside the old one" ([conventions.md](../../.ai/steering/conventions.md), "Events").
    The entity `version` inside a payload orders state snapshots and is distinct from the schema version.
- **Why:** independent deployment requires consumers to keep working with the provider versions supported during
  rollout and rollback ([tech-stack.md](../../.ai/steering/tech-stack.md)).
- **Alternatives:** header or media-type versioning for HTTP is **not recorded**.

### 1.6 Service-to-service authentication (MET-116)

- **Decision:**
  - Humans: RS256 JWTs signed by core-backend and verified by the other services with the public key. There is no
    API gateway ([tech-stack.md](../../.ai/steering/tech-stack.md), "Why JWT with JWKS, and no API gateway service?").
  - Machine callers: "separate opaque bearer secrets for payment and the validator group", compared in constant time,
    sent as `Authorization: Bearer` by the shared client.
  - AMQP: "an explicit non-guest user and non-empty password" per connection.
  - Source: [service-auth design](../../.ai/sdd/specs/service-auth/design.md).
- **Why:** services verify human tokens without reading core's database (NFR-004, NFR-050). The machine tokens "prove
  membership in their respective trusted group, not unique per-process or per-device identity"
  ([service-auth design](../../.ai/sdd/specs/service-auth/design.md)).
- **Alternatives:**
  - A custom gateway: rejected, as it "would be one more component to build and one more point of failure"
    ([tech-stack.md](../../.ai/steering/tech-stack.md)).
  - Per-device identity: named in the design as what the bearer secrets do **not** provide; a reason is **not
    recorded**.
  - mTLS: **not recorded**.
- **Failure handling:** missing credentials fail before any I/O; a missing or wrong token gets the API's usual
  `401`; a guest broker user is refused (`require_broker_credentials`).
- **Current limits:** JWKS is not fetched at runtime; the public key is read from a file
  ([nfr-010-sync-async.md](../testing/nfr-010-sync-async.md), JWKS row).

### 1.7 Idempotency keys and correlation ids as headers

- **Decision:**
  - Retry-safe writes (purchase, validation) carry `Idempotency-Key` (UUID) as an HTTP header. The same key and
    payload replay the stored response, and a different payload gets `409 IDEMPOTENCY_KEY_REUSED`.
  - Every request carries `X-Correlation-Id`, created if missing and returned. The outbound wrapper forwards it, and
    events carry it as `correlationId`.
  - Source: [conventions.md](../../.ai/steering/conventions.md), "API" and "Calls between components";
    `metro_common.correlation.HEADER`.
- **Why:**
  - Idempotency makes retries safe (NFR-013).
  - The correlation id follows one request across services in logs (NFR-070,
    [nfr-070-correlated-logs.md](../testing/nfr-070-correlated-logs.md)).
  - Why headers rather than body fields: **not recorded**. The headers apply to every endpoint without changing
    resource schemas, but no source states this as the reason.
- **Interoperability:** both are plain HTTP headers, set by the browser app, the simulators and the shared client.
  payment-sim's idempotency key is the purchase id.
- **Gap:** payment-sim does not log `correlation_id`
  ([runbook](../operations/runbook.md), MET-127; on its branch until merged).

## 2. Interaction table

These are all interactions of the MET-89 table ([nfr-010-sync-async.md](../testing/nfr-010-sync-async.md)), plus the
occupancy staff API. The "Notification consumer outage" row there is a failure scenario of an interaction below, not
a separate interaction. **No contract file** marks a gap.

| Interaction | Mechanism | Protocol | Format | Contract file |
|---|---|---|---|---|
| validator-sim → ticketing `POST /api/ticketing/v1/validations` | sync | HTTP/1.1 REST, `Authorization: Bearer` validator token, `Idempotency-Key`, `X-Correlation-Id` | JSON | [ticketing OpenAPI](../../contracts/openapi/ticketing.v1.json) |
| Browser → ticketing API (catalogue, purchase, tickets) through the web nginx | sync | HTTP REST, JWT bearer | JSON | [ticketing OpenAPI](../../contracts/openapi/ticketing.v1.json) |
| Browser → core API (sign-in, network, schedules) through the web nginx | sync | HTTP REST, JWT bearer | JSON | **No contract file**: runtime `/api/core/v1/schema` only |
| Browser → notification API (inbox, preferences, subscriptions) through the web nginx | sync | HTTP REST, JWT bearer | JSON | **No contract file**: runtime `/api/notifications/v1/schema` only |
| ticketing purchase → payment-sim | sync, one attempt; reconciler replays | HTTP REST, `Authorization: Bearer` service token, idempotency key = purchase id | JSON | [payment-sim OpenAPI](../../contracts/openapi/payment-sim.v1.json), [HTTP exchange example](../../contracts/examples/payment.v1.json), [deployed baseline](../../contracts/deployed/baselines/payment-sim.v1.json) |
| disruption-sim → core staff disruptions API | sync | HTTP REST, JWT (staff) | JSON | **No contract file** (core) |
| core → notification: disruption, trip and schedule changes | async | AMQP 0-9-1, exchange `metro.events`, routing keys `core.disruption.*`, `core.trip.*`, `core.schedule.*` | JSON envelope | **No contract file**: models in `packages/metro_common/metro_common/events/core.py` only; [consumer consistency semantics](../../contracts/events/consistency.md) |
| ticketing → notification: `TicketPurchased` | async | AMQP 0-9-1, `metro.events`, `ticketing.ticket.purchased` | JSON envelope | [JSON Schema](../../contracts/events/ticket-purchased.v1.schema.json), [AsyncAPI](../../contracts/events/ticketing.asyncapi.v1.json), [example](../../contracts/examples/ticket-purchased.v1.json), [deployed baseline](../../contracts/deployed/baselines/ticket-purchased.v1.schema.json), [consumer consistency semantics](../../contracts/events/consistency.md) |
| core → notification: `PassengerAccountDeleted` (FR-023, NFR-056) | async | AMQP 0-9-1, `metro.events`, `core.account.deleted` (outbox relay; notification binds `core.#`) | JSON envelope; payload `passengerId`, `deletedAt` only | [JSON Schema](../../contracts/events/passenger-account-deleted.v1.schema.json), [example](../../contracts/examples/passenger-account-deleted.v1.json) |
| ticketing → occupancy: `TicketValidated` | async | AMQP 0-9-1, `metro.events`, `ticketing.ticket.validated` | JSON envelope (anonymized payload) | [JSON Schema](../../contracts/events/ticket-validated.v1.schema.json), [AsyncAPI](../../contracts/events/ticketing.asyncapi.v1.json), [example](../../contracts/examples/ticket-validated.v1.json), [consumer consistency semantics](../../contracts/events/consistency.md) |
| occupancy → core: schedule ingestion | sync, on demand | HTTP REST (`CoreScheduleClient`) | JSON | **No contract file** (core) |
| core → occupancy: trip and schedule updates | async | AMQP 0-9-1, `metro.events`, bindings `core.trip.#`, `core.schedule.#` | JSON envelope | **No contract file**: models in `metro_common/events/core.py` only; [consumer consistency semantics](../../contracts/events/consistency.md) |
| Staff client → occupancy staff API (not routed through the web nginx) | sync | HTTP REST, JWT (staff) | JSON | [occupancy OpenAPI](../../contracts/openapi/occupancy.v1.json) |
| ticketing / notification → core JWKS | none today (public key read from a file) | — | — | — |
| notification → SMTP (Mailpit) | none today (the e-mail dispatcher only logs) | — | — | — |

## 3. Limitations

- **Not recorded:** the reasons for not choosing gRPC, GraphQL, Redis streams, webhooks or polling, Avro or Protobuf,
  header versioning or mTLS. No source in the repository considers them.
- **Contract gaps:**
  - core-backend and notification-service have no committed OpenAPI file;
  - core's events have no committed JSON Schema or AsyncAPI.

  Committing them would change `contracts/`, which this task does not do.
- **Stale scope note:** [contracts/README.md](../../contracts/README.md) "Scope" still lists validation and occupancy
  APIs as pending, although `ticketing.v1.json` (validations) and `occupancy.v1.json` now exist.
- **Unmerged links:** `nfr-015-consistency.md` (MET-94) and `docs/operations/runbook.md` (MET-127) are on their own
  branches; those two links resolve once they are merged.
