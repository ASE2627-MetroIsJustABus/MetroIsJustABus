# Tasks — Inter-component call timeouts (NFR-012, MET-91)

**Status:** Implemented on branch `MET-91-call-timeouts`. Decisions and the go-ahead for steps 2–5 came from the product owner's answers of 2026-12-07; the spec still needs team review before merge (CT-T1).

| ID | Task | Where | Covers | Depends on | Done when |
|---|---|---|---|---|---|
| CT-T1 | **Spec**: requirements, design call table, tasks. | `.ai/sdd/specs/call-timeouts/` | CT-01..09 | — | Reviewed with the team decisions of 2026-12-07 recorded. |
| CT-T2 | **HTTP timeouts as settings** (`HTTP_CONNECT_TIMEOUT_SECONDS`, `HTTP_READ_TIMEOUT_SECONDS`) read by the single `ServiceHttpClient`. | ticketing, notification | CT-02 | CT-T1 | Settings tests and fault-injection tests (ConnectTimeout, ReadTimeout, ConnectError, 5xx) pass: 202 `PENDING` + `Retry-After`, no ticket, one attempt. |
| CT-T3 | **RabbitMQ connection parameters as settings** and passed to `pika.ConnectionParameters`. | ticketing relay, core relay, notification consumer | CT-04 | CT-T1 | Tests assert the values reach pika; connection failure leaves rows `PENDING`. |
| CT-T4 | **Exit non-zero with one log line** when a relay or the consumer cannot connect or loses the connection. | the three commands | CT-05 | CT-T3 | Command tests: exit code 1, no ack, rows `PENDING`. |
| CT-T5 | **Restart policy** for relay and consumer in the local MET-83 compose file. | `tests/system/` | CT-05 | — | `restart: unless-stopped` present; step-4 c shows restarts. |
| CT-T6 | **PostgreSQL `connect_timeout`** via `POSTGRES_CONNECT_TIMEOUT_SECONDS`. | core, ticketing, notification | CT-09 | — | Settings tests. |
| CT-T7 | **Web fetch timeout 15 s** combined with the caller's signal. | `apps/web/src/api` | CT-06 | — | Unit test with `node --test`; lint and build pass. |
| CT-T8 | **nginx timeouts and JSON 502/503/504** on `/api/*`. | `apps/web/nginx.conf` | CT-07, CT-08 | — | `nginx -t` passes; step-4 d shows the JSON body within the bound. |
| CT-T9 | **Real-dependency checks** (payment-sim slow and stopped, RabbitMQ stopped, backend stopped behind nginx). | `tests/system/`, `docs/testing/nfr-012-timeouts.md` | Linear criterion 3 | CT-T2..T8 | Evidence with measured times, results, recovery and limitations. |

Blocked elsewhere: automatic completion of `PENDING` purchases (MET-27), OQ-01, deployment of worker roles (MET-147).
