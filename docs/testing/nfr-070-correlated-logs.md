# NFR-070 — Correlated Structured Logs (`MET-125`)

This document records the architecture and verification evidence for **NFR-070**: every component emits structured JSON logs carrying a `correlation_id` that follows requests across synchronous HTTP calls and asynchronous domain events without exposing passwords, tokens, or unnecessary personal data.

## 1. Per-Component Structured Logging & Redaction

All three backend services (`core-backend`, `ticketing-service`, `notification-service`) configure `structlog` with:
- `structlog.contextvars.merge_contextvars` (automatically injects bound `correlation_id`)
- `structlog.processors.add_log_level` & `TimeStamper(fmt="iso", utc=True)`
- `redact_secrets` processor (`common/logging.py`), replacing secret keys (`authorization`, `token`, `jwt`, `password`, `payment_method_token`, `paymentmethodtoken`) with `"[redacted]"`
- `structlog.processors.JSONRenderer()`

Shared correlation context lives in `packages/metro_common/metro_common/correlation.py` (`HEADER = "X-Correlation-Id"`, `get_correlation_id`, `set_correlation_id`, `reset_correlation_id`).

## 2. Synchronous Cross-Component Trace

1. **Ingress (`CorrelationIdMiddleware` in each service):** Reads `X-Correlation-Id` (or generates a UUIDv4 if missing/malformed), stores it in the request `ContextVar`, binds `correlation_id` to `structlog.contextvars`, and echoes `X-Correlation-Id` on the HTTP response.
2. **Outbound HTTP (`ServiceHttpClient` in `ticketing-service/common/http.py` and `notification-service/common/http.py`):** Reads `get_correlation_id()` and attaches `X-Correlation-Id` on outbound synchronous calls (e.g., `ticketing-service` calling payment simulator / `core-backend`).
3. **Structured Log Output (representative synchronous flow):**
   ```json
   {"event":"ticketing_request_handled","correlation_id":"sync-trace-corr-001","password":"[redacted]","token":"[redacted]","level":"info","timestamp":"2026-12-03T21:35:00Z"}
   ```

## 3. Asynchronous Cross-Component Trace

1. **Producer (`ticketing-service` / `core-backend`):** Stores `correlation_id` on the outbox event envelope (`OutboxEvent.correlation_id` / `"correlationId"` in the AsyncAPI envelope) and logs `correlation_id` on domain events without passwords or tokens.
2. **Consumer (`notification-service/inbox/services.py`):** `record_inbox_event` persists `correlation_id` in `InboxEvent` and emits:
   ```json
   {"event":"inbox_event_recorded","event_id":"...","event_type":"ticketing.ticket.purchased","producer":"ticketing-service","correlation_id":"async-event-trace-99","level":"info","timestamp":"2026-12-03T21:35:01Z"}
   ```

## 4. Test Coverage

- `apps/core-backend/common/tests/test_correlation.py` (`@pytest.mark.req("NFR-070")`)
- `apps/ticketing-service/common/tests/test_correlation.py` (`@pytest.mark.req("NFR-070")`) — middleware, secret redaction, and `ServiceHttpClient` synchronous `X-Correlation-Id` propagation
- `apps/notification-service/common/tests/test_correlation.py` (`@pytest.mark.req("NFR-070")`) — middleware and `record_inbox_event` asynchronous `correlation_id` log trace
- `apps/ticketing-service/purchases/tests/test_purchase_api.py` (`@pytest.mark.req("NFR-070")` / `TicketPurchased` outbox `correlationId` preservation)
