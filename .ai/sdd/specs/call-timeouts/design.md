# Design — Inter-component call timeouts (NFR-012)

Implements [requirements.md](requirements.md). Values not listed here come from
[conventions.md](../../steering/conventions.md) (Calls: connect 1 s, read 3 s, at most 3 retries for idempotent calls).
Existing decisions are referenced, not re-decided: ticket-purchase design §6.1–§6.3 (one in-request payment
attempt, reconciler), the outbox relay (conventions.md, Events) and A-06 (notification channels).

## 1. Timeout chain

```text
browser fetch 15 s  >  nginx proxy read 10 s (connect 2 s)  >  backend dependency call <= 4 s (connect 1 s + read 3 s)
gunicorn worker timeout 30 s (gunicorn default; the Dockerfiles pass no --timeout) is the outermost bound
```

The innermost call always gives up first, so each layer returns its own documented result instead of being cut off
by the layer outside it (CT-08).

## 2. Call table

Times are the configured defaults; the env variable sets each one.

| # | Caller → callee | Protocol | Timeouts (env variable = default) | Failure behaviour | Retry / recovery | Caller-visible result | Proved by |
|---|---|---|---|---|---|---|---|
| 1 | ticketing purchase API → payment-sim `POST /api/payment-sim/v1/payments` | HTTP, `common/http.py` `ServiceHttpClient` | `HTTP_CONNECT_TIMEOUT_SECONDS` = 1, `HTTP_READ_TIMEOUT_SECONDS` = 3 (write and pool = read) | Connect/read timeout, refused connection, any non-200 (incl. 5xx, 409), malformed body → `UNCERTAIN` (`purchases/clients.py`). Purchase stays `PENDING`, no ticket, `attempts` = 1, `next_attempt_at` set. A charge at the sim may exist (sim_slow records the approval first). | No in-request retry (ticket-purchase N-09). A client retry with the same `Idempotency-Key` replays the stored `PENDING` answer and does **not** call payment-sim again. Automatic completion is the reconciler of ticket-purchase §6.3 (MET-27, not on this branch). | **202 `PENDING`** + `Retry-After: PURCHASE_RETRY_AFTER_SECONDS` — **pending OQ-01** (202 vs 503) | `apps/ticketing-service/purchases/tests/test_nfr012_payment_timeouts.py`; step-4 evidence a, b |
| 2 | ticketing outbox relay (`publish_outbox`) → RabbitMQ | AMQP 0-9-1, pika `BlockingConnection` | `RABBITMQ_SOCKET_TIMEOUT_SECONDS` = 5, `RABBITMQ_STACK_TIMEOUT_SECONDS` = 10, `RABBITMQ_CONNECTION_ATTEMPTS` = 3, `RABBITMQ_RETRY_DELAY_SECONDS` = 2, `RABBITMQ_HEARTBEAT_SECONDS` = 60, `RABBITMQ_BLOCKED_CONNECTION_TIMEOUT_SECONDS` = 300 | Cannot connect after the attempts, or the connection/channel is lost while publishing → the pass stops, rows stay `PENDING` (the interrupted row's attempt is rolled back), the command logs `outbox_relay_connection_failed` once and exits 1. A per-message failure (other exception, nack, broker return) → that row stays `PENDING`, `attempts`+1 (existing relay behaviour). | Container restart policy restarts the relay; the next pass republishes with the same `eventId` (consumers deduplicate, NFR-013). | None to passengers: purchases still return 201; events are delayed, not lost. | `apps/ticketing-service/outbox/tests/test_nfr012_rabbitmq_connection.py`; step-4 evidence c |
| 3 | core-backend outbox relay → RabbitMQ | AMQP, pika | same variables and defaults as #2 | same as #2 | same as #2 | None to passengers; staff changes still commit. | `apps/core-backend/outbox/tests/test_nfr012_rabbitmq_connection.py` |
| 4 | notification consumer (`consume_events`) → RabbitMQ | AMQP, pika | same variables and defaults as #2 | Initial connect failure or a lost connection while consuming → logs `notification_consumer_connection_lost`, exits 1. No in-process reconnect. Messages not yet acknowledged stay in the queue. | Container restart policy; the broker redelivers unacknowledged messages; `inbox_event` and the notification unique key make redelivery a no-op (FR-066). | Inbox updates are delayed while the broker is down; existing notifications stay readable. | `apps/notification-service/notifications/tests/test_nfr012_consumer_connection.py`; step-4 evidence c |
| 5 | disruption-sim → core-backend staff API | HTTP | `DISRUPTION_SIM_TIMEOUT_SECONDS` = 10 (all phases) | Transport error → `DisruptionSimulatorError`; 4xx/5xx → typed errors; CLI exits | None (operator reruns) | Simulator CLI error | Existing simulator tests. **Unchanged by decision D-CT-2:** it models an external client, not a service-to-service call. |
| 6 | validator-sim → ticketing `POST /validations` | HTTP | `VALIDATOR_SIM_TIMEOUT_SECONDS` = 10 | Transport error / 4xx / 5xx → typed errors; CLI exits | A retry with the same `Idempotency-Key` is safe (FR-045) | Simulator CLI error | Existing simulator tests. **Unchanged by D-CT-2:** it models a validator device. |
| 7 | web app (browser) → `/api/*` | HTTP, `openapi-fetch` | 15 s, `REQUEST_TIMEOUT_MS` in `apps/web/src/api/timeout.ts` (build-time constant; the web app has no runtime config) | `AbortSignal.timeout` combined with React Query's own signal → the request is aborted and the query/mutation fails | No automatic retry (`retry: false`); the purchase keeps its idempotency key so the user can retry safely | The normal UI messages `error` / `stale`, no technical details | `apps/web/tests/unit/fetch-timeout.unit.ts` |
| 8 | nginx (web image) → core-api, ticketing-api, notification-api | HTTP reverse proxy | `proxy_connect_timeout 2s`, `proxy_send_timeout 10s`, `proxy_read_timeout 10s` (`apps/web/nginx.conf`) | Backend refuses the connection → nginx 502; backend address unreachable (stopped container) → 504 after the 2 s connect timeout; no answer within 10 s → 504. nginx's own 502/503/504 are answered by `@api_unavailable` with the standard shape `{"error":{"code":"DEPENDENCY_UNAVAILABLE","message":…,"correlationId":…}}` and the original status. Backend responses (including a backend's own 503) pass through unchanged (`proxy_intercept_errors` stays off). | None at nginx | 502/503/504 JSON, `DEPENDENCY_UNAVAILABLE` (conventions.md code for an unavailable dependency; no new code invented) | Step-4 evidence d |
| — | each Django service → its own PostgreSQL | libpq | `POSTGRES_CONNECT_TIMEOUT_SECONDS` = 5 → `DATABASES.default.OPTIONS.connect_timeout` | Connection attempt fails after 5 s instead of waiting for the OS TCP timeout | Request fails with the generic 500 / readiness fails | Not an inter-component call (principle 4: each service owns its database); bounds start-up and readiness waits (CT-09). payment-sim uses SQLite and has no network connection. | `common/tests/test_nfr012_settings.py` per service |
| — | ticketing / notification → core-backend JWKS | — | — | **Not a call today**: both read core's public key from a file (`JWT_PUBLIC_KEY_FILE`). Add a timeout through the service's HTTP client when JWKS fetching is introduced (OQ-06, N-13). | — | — | — |
| — | notification → Mailpit (SMTP) | — | — | **Not a call today**: `default_email_dispatcher` only logs. Set Django's `EMAIL_TIMEOUT` when SMTP sending is introduced (A-06). | — | — | — |
| — | notification `ServiceHttpClient` | HTTP | same variables as #1 | Present but unused; reads its timeouts from settings like ticketing's client | — | — | `apps/notification-service/common/tests/test_nfr012_settings.py` |

## 3. Bounds in numbers

| Call | Worst case before the caller gets its answer |
|---|---|
| #1 payment-sim | connect 1 s + read 3 s ≈ **4 s** (refused: immediate). httpx's read timeout applies to each socket read, not the whole response: a dependency that trickles bytes could exceed 4 s. payment-sim answers in one write, so this does not occur today; a total deadline would be needed for a streaming dependency. |
| #2–#4 RabbitMQ connect | refused: 3 attempts + 2 × 2 s delay ≈ **4 s**; unreachable (black-holed): up to 3 × 10 s + 2 × 2 s ≈ **34 s**; then exit 1 and restart |
| #7 browser | **15 s** |
| #8 nginx | refused: immediate 502; connect **2 s**; no answer **10 s** → 504 |
| PostgreSQL connect | **5 s** |

**Name resolution is outside these settings.** When a dependency's container is stopped, its Docker DNS name stops
resolving and the lookup (`getaddrinfo`) is bounded by the resolver, not by httpx or pika. Measured on the local
MET-83 stack (docs/testing/nfr-012-timeouts.md): about 4 s for ticketing → payment-sim and about 5 s per pika
connection attempt (3 attempts + 2 × 2 s ≈ 19 s for `publish_outbox --once`). Still finite and within the
34 s worst case above, but it depends on the host's resolver configuration. pika raises the resolver's
`socket.gaierror` itself rather than an `AMQPError`, so the relays and the consumer treat `OSError` like an
unavailable broker (found by the real-dependency check, covered by tests).

## 4. Publisher-confirm wait (D-CT-3)

pika's `BlockingChannel.basic_publish` with `confirm_delivery()` blocks until the broker acks, nacks or returns the
message; it has no per-publish timeout parameter, and bounding it would require running the publish on another
thread or patching pika internals. This was not done. The wait is bounded by the connection itself: a broker that
goes away produces a socket error, or a missed-heartbeat close while pika is waiting inside `basic_publish` (pika only
services heartbeats during its own I/O, so an idle relay between passes notices a dead connection on its next
publish); the publish then raises, the relay stops (CT-05) and the row stays `PENDING`. A broker that blocks publishers (resource alarm) is bounded by
`blocked_connection_timeout` (300 s). Recorded as a limitation.

## 5. Known issues and follow-ups

| Issue | Effect | Follow-up |
|---|---|---|
| Automatic completion of a `PENDING` purchase needs the reconciler (ticket-purchase §6.3) | On this branch a purchase left `PENDING` by a timeout stays `PENDING`; a client retry with the same key only replays 202 | MET-27 (branch `MET-27-purchase-reconciler`) |
| 202 vs 503 (OQ-01) | The documented caller result for #1 may change | Team decision OQ-01 |
| payment-sim 409 → `UNCERTAIN` | With a reconciler, a purchase whose key conflicts at the sim would be retried forever and never completed or alerted | Follow-up issue; ties into OQ-05 (alert on stuck `PENDING`) |
| No restart policy for relay/consumer in `deploy/stack/dev.yml` | Those roles are not deployed there yet | MET-147 (deploy worker roles with `restart_policy: condition: on-failure`) |

## 6. Restart policies

- `tests/system/distributed-architecture.compose.yml` (local MET-83 stack): `relay` and `notification-consumer`
  get `restart: unless-stopped` (CT-05).
- `deploy/stack/dev.yml`: no relay or consumer services exist yet; the existing services use
  `restart_policy: condition: on-failure`. Adding the worker roles is MET-147.
