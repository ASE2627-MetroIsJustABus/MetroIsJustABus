# NFR-012 — Inter-component call timeouts (MET-91)

Linear: [MET-91](https://linear.app/metroisjustabus-ase/issue/MET-91). Spec: [.ai/sdd/specs/call-timeouts/](../../.ai/sdd/specs/call-timeouts/)
(design.md §2 is the call table). Branch `MET-91-call-timeouts`, base `origin/main` `8aa5302`.
All runs on 2026-12-07 (UTC), developer laptop (Windows 11, Docker 29.9.3), disposable local MET-83 Compose stack.
**Not** the dev VM or production.

## What was measured

Linear criterion 3: stop or delay a real dependency and verify bounded waiting, the documented caller result and
retry/recovery without unintended business effects.

```bash
uv run tests/system/run_call_timeouts.py --out docs/testing/nfr-012-timeouts/final
```

The script builds and starts the MET-83 stack through `run_distributed_architecture.demonstrate()` (the MET-83
browser scenario passes first), runs the scenarios below on the healthy stack through the web app's nginx
(`/api/*`, the same path the browser uses), and tears the stack down. It registers its own throw-away passenger;
the generated password and token stay in memory and are checked not to appear in the output.

Raw results: [final/results.json](nfr-012-timeouts/final/results.json) (final code, 17:54–17:56 UTC) and
[run-1-before-oserror-fix/results.json](nfr-012-timeouts/run-1-before-oserror-fix/results.json) (first run,
17:45–17:46 UTC, which found the gap described under "Defect found").

## Results (final run)

### a) payment-sim slower than the read timeout

Token `sim_slow`: payment-sim records the approval, then answers after `SIM_SLOW_SECONDS` (default 4 s > read 3 s).

| Observation | Result |
|---|---|
| Caller wall-clock (`POST /api/ticketing/v1/purchases`) | **3.18 s** (read timeout 3 s) |
| Response | **202 `PENDING`**, `Retry-After: 5` — pending OQ-01 |
| Ticketing DB | purchase `PENDING`, attempts 1, tickets 0, outbox 0 |
| payment-sim | `APPROVED`, `chargeCount` 1, `requestCount` 1 |
| Client retry with the same `Idempotency-Key` | 202 `PENDING` in 0.03 s; payment-sim `requestCount` still 1 (not re-driven) |

The purchase was charged at the simulator but has no ticket. This is the window the ticket-purchase design
accepts and closes with the reconciler (§6.3), which is **not on this branch** (MET-27). No duplicate effect:
one charge, no ticket, no event.

### b) payment-sim stopped, then started

| Observation | Result |
|---|---|
| Caller wall-clock | **4.03 s** |
| Response | **202 `PENDING`**, `Retry-After: 5` |
| Ticketing DB | purchase `PENDING`, attempts 1, tickets 0, outbox 0 |
| payment-sim back after `docker start` | 0.7 s |
| Client retry with the same key after recovery | 202 `PENDING`, purchase unchanged (not re-driven) |
| payment-sim record for that purchase | none (404): it was never charged |
| New purchase after recovery | **201 `COMPLETED`** in 0.06 s |

Why 4 s and not 1 s: a stopped container's name no longer resolves on the Docker network, so the time goes into
name resolution (`getaddrinfo`), which httpx's connect timeout does not cover. It is bounded by the resolver, not by
our settings (design.md §3). A refused connection to a known address returns at once (unit test
`test_a_refused_connection_is_uncertain_immediately`).

### c) RabbitMQ stopped, then started

| Observation | Result |
|---|---|
| Purchase while the broker is down | **201 `COMPLETED`** in 0.06 s (purchase does not wait on the broker) |
| Its outbox row while down | `PENDING`, attempts 0 |
| `manage.py publish_outbox --once` while down | **exit 1 after 17.9 s**, last stderr line `CommandError: RabbitMQ is unavailable; pending events stay PENDING. Exiting for restart.` (3 attempts with ~5 s name resolution each + 2 × 2 s retry delay) |
| Relay container | restarted by `restart: unless-stopped` (restart count 2), 2 × `outbox_relay_connection_failed` |
| Notification consumer | restarted (restart count 2 while down, 3 after recovery), 3 × `notification_consumer_connection_lost` |
| RabbitMQ ready after `docker start` | 5.8 s |
| Outbox row published | 6.1 s after the broker was ready |
| Inbox notification created | 2.8 s after publishing |
| Delivered exactly once | notification-service: 1 inbox event, 1 inbox notification, 1 notification record for that `eventId` |

The broker runs on tmpfs in this stack, so its queues disappear on stop. Until the restarted consumer has
re-declared its queue, the relay's mandatory publishes come back unroutable and the row stays `PENDING`; the row
reached attempts 16 before it was routed. Each attempt republished the same `eventId`; only one notification
resulted.

### d) Backend stopped or hung behind nginx

| Observation | Result |
|---|---|
| core-api stopped, `GET /api/core/v1/lines` | **504 in 2.01 s** (`proxy_connect_timeout 2s`: the stopped container's address no longer answers) |
| Body | `{"error":{"code":"DEPENDENCY_UNAVAILABLE","message":"A required service is unavailable. Please try again later.","correlationId":"nfr012-core-down"}}`, `application/json` |
| core-api back after `docker start` | 2.8 s, then 200 |
| notification-api paused (accepts, never answers), `GET /api/notifications/v1/inbox` | **504 in 10.03 s** (`proxy_read_timeout 10s`), same JSON shape |
| After unpause | 200 |

A refused connection gives nginx's 502 in the same shape. That was checked separately with the web image's nginx
(1.28.2): 502 in 0.02 s, and an X-Correlation-Id containing quotes was replaced by nginx's request id. The browser's
15 s timeout is longer than all of these, so passengers see nginx's answer first.

## Defect found by the first run (fixed)

In run 1, `publish_outbox --once` with RabbitMQ stopped exited 1 with an unhandled `socket.gaierror`
traceback instead of the documented log line: pika raises the resolver's error itself, not an `AMQPError`.
The relays and the consumer now treat `OSError` like an unavailable broker, with a test in each component.
The spec review then found that a connection lost *while publishing* made the relay fail every remaining row and
reconnect in-process; it now stops the pass and exits (CT-05), also with tests. The final run above is on the
fixed code.

## Automated tests

| Component | New tests | Covers |
|---|---|---|
| ticketing-service | `purchases/tests/test_nfr012_payment_timeouts.py` (9), `outbox/tests/test_nfr012_rabbitmq_connection.py` (7), `common/tests/test_nfr012_settings.py` (11) | ConnectTimeout, ReadTimeout, ConnectError, 500, 503 → 202 `PENDING` + `Retry-After`, no ticket, no event, one attempt; same-key retry not re-driven; hung and refused real sockets bounded; relay parameters, unreachable/unresolvable broker, nack, lost connection while publishing, exit 1 |
| core-backend | `outbox/tests/test_nfr012_rabbitmq_connection.py` (7), `common/tests/test_nfr012_settings.py` (9) | same relay cases; settings and defaults |
| notification-service | `notifications/tests/test_nfr012_consumer_connection.py` (5), `common/tests/test_nfr012_settings.py` (12) | consumer parameters, lost connection → exit 1 without ack, unreachable/unresolvable broker; settings; HTTP client reads settings |
| web | `tests/unit/fetch-timeout.unit.ts` (4, `npm run test:unit`) | 15 s default, abort with `TimeoutError`, caller's signal still cancels, fast answers unchanged |

## Limitations

- Local disposable stack only; the dev VM and production were not tested. `deploy/stack/dev.yml` has no relay or
  consumer services yet (MET-147).
- Automatic completion of a `PENDING` purchase is the reconciler of MET-27, not on this branch; a client retry with
  the same key only replays 202.
- The 202 `PENDING` result is pending OQ-01 (202 vs 503).
- payment-sim 409 is still treated as uncertain; with a reconciler it would retry forever (design.md §5).
- Name resolution of a stopped dependency is bounded by the resolver, not by our timeout settings (b, c).
- The publisher-confirm wait has no per-publish bound in pika's `BlockingConnection` (design.md §4).
- nginx behaviour (CT-07/CT-08) is proved by this evidence, not by an automated test in CI; the web unit test is not
  run by CI (there is no web CI job).
- JWKS and SMTP calls do not exist yet; they need a timeout when introduced.
