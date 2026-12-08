# Requirements — Inter-component call timeouts (NFR-012)

**Component:** cross-cutting (`apps/ticketing-service`, `apps/core-backend`, `apps/notification-service`, `apps/web`)
**Status:** DRAFT for team review (MET-91); decisions of 2026-12-07 recorded in §3
**Baseline:** Requirements Specification v0.2, NFR-012 (Must): "Every inter-component call shall have a timeout and defined behaviour on failure."
**Linear:** [MET-91](https://linear.app/metroisjustabus-ase/issue/MET-91)

---

## 1. Acceptance criteria (Linear)

1. Each inter-component call has a finite configured timeout and documented failure behaviour.
2. Fault-injection tests verify the expected response when a dependency times out or is unavailable.
3. Stop or delay a real dependency and verify bounded waiting, the documented caller result and retry/recovery behaviour without unintended business effects.

## 2. Requirements

| ID | Requirement | Priority | Source |
|---|---|---|---|
| **CT-01** | Every inter-component call listed in design.md §2 has a finite connect timeout and a finite bound on waiting for the answer. | Must | NFR-012 |
| **CT-02** | Timeouts of service-to-service calls are configuration (`config/env.py` → settings), with the values of conventions.md (Calls) as defaults. The single HTTP client of a service reads them from settings. | Must | Team decision 2026-12-07 (MET-91) |
| **CT-03** | A timeout, refused connection or 5xx from a dependency never produces an invented business result, never leaks internals, and never creates a duplicate business effect (no second ticket, no second notification). | Must | NFR-012, principles 1–3, NFR-063 |
| **CT-04** | RabbitMQ connections (outbox relays, notification consumer) use bounded connect parameters: `socket_timeout` 5 s, `stack_timeout` 10 s, `connection_attempts` 3, `retry_delay` 2 s, `heartbeat` 60 s, `blocked_connection_timeout` 300 s, all configurable. | Must | Team decision 2026-12-07 (MET-91) |
| **CT-05** | A relay or consumer that loses or cannot open its broker connection logs one clear event and exits non-zero; recovery is the container restart policy. No in-process reconnect loop. Unconfirmed events stay `PENDING`; unacknowledged messages are redelivered by the broker. | Must | Team decision 2026-12-07 (MET-91), NFR-021 |
| **CT-06** | The web app aborts an API request after 15 s and shows its normal error/stale message. | Must | Team decision 2026-12-07 (MET-91) |
| **CT-07** | The web app's proxy (nginx) to the backends uses connect 2 s, send 10 s, read 10 s, and answers its own 502/503/504 on `/api/*` with the standard JSON error shape, without upstream details. | Must | Team decision 2026-12-07 (MET-91), conventions.md (API errors) |
| **CT-08** | Timeouts are ordered so that the innermost call gives up first: backend dependency call (≤ 4 s) < nginx (10 s) < browser (15 s) < gunicorn worker timeout (30 s). | Must | Team decision 2026-12-07 (MET-91) |
| **CT-09** | Each service's own PostgreSQL connection has a configurable `connect_timeout` (default 5 s). Not an inter-component call; it bounds start-up and readiness waits. | Should | Team decision 2026-12-07 (MET-91) |

## 3. Decisions taken for this spec (team, 2026-12-07)

| ID | Decision |
|---|---|
| D-CT-1 | ticketing → payment-sim keeps connect 1 s / read 3 s (conventions.md). |
| D-CT-2 | disruption-sim and validator-sim keep their 10 s timeout: they model external clients and devices, not internal service-to-service calls. |
| D-CT-3 | The publisher-confirm wait is bounded only if pika's `BlockingConnection` allows it cleanly; otherwise it is documented as a limitation (see design.md §4). |
| D-CT-4 | Payment recovery stays as specified by the ticket-purchase design §6.3 (reconciler, MET-27). This task does not depend on MET-27. |
| D-CT-5 | The caller result for an unreachable or slow payment-sim is the current one, 202 `PENDING` + `Retry-After`, **pending OQ-01** (ticket-purchase spec). |
| D-CT-6 | payment-sim 409 stays mapped to "uncertain" (known issue, design.md §5). |
| D-CT-7 | JWKS fetch and SMTP sending are not calls today; they get a timeout when introduced. |

## 4. Open questions (not decided here)

| ID | Question | Owner |
|---|---|---|
| OQ-01 (ticket-purchase) | 202 `PENDING` vs 503 when payment-sim is unavailable. | Team |
| OQ-06 (ticket-purchase) | JWKS cache TTL and cold-cache behaviour; the JWKS fetch timeout follows from it. | Team |
