# MET-96 / NFR-020 — Design

## Why isolation already holds (architecture, no code change expected)

- Core-backend and ticketing-service make no synchronous call to notification-service. Their changes leave
  through the transactional outbox and RabbitMQ (`metro.events`); the notification consumer reads its own
  durable queue `notification-service.events` (principle 5, NFR-010 sync/async map).
- The web ingress proxies `/api/notifications/` with a runtime resolver and a variable upstream, so nginx starts
  and serves other locations while `notification-api` does not resolve; it answers the notification location
  with the standard `DEPENDENCY_UNAVAILABLE` body (conventions, API).

## Static guard (`tests/architecture/test_nfr020_failure_isolation.py`)

1. Runtime Python of core-backend, ticketing-service, occupancy-service, payment-sim, validator-sim,
   disruption-sim and metro_common does not mention the notification host names or the
   `/api/notifications/` route (tests and migrations excluded). Negative controls prove the matcher fires.
2. In both stacks (`deploy/stack/dev.yml`, `tests/system/distributed-architecture.compose.yml`) no service
   other than the notification services and the web ingress has `depends_on` on, or an environment value
   pointing at, a notification service.
3. `apps/web/nginx.conf` proxies `/api/notifications/` through a `set $upstream` variable with a `resolver`
   (no static upstream that would stop nginx from starting) and maps upstream failures to `@api_unavailable`.

## Deployed check (`tests/system/run_component_isolation.py`)

Reuses `run_distributed_architecture.demonstrate(on_stack=...)` like NFR-003/NFR-022, so build, secrets and
owned cleanup are unchanged. On the healthy stack:

1. **Seed (owning service only):** in core-api, the demo network (`seed_network`) plus one published schedule
   for line L1 with one trip, valid on a fixed service date, through the schedule services.
2. **Baseline:** through the web ingress, record status and body of the consultation set — lines, stops, line
   stops, stops of a stop's lines, line schedule and stop departures for the service date — plus the inbox
   of a fresh passenger (200).
3. **Outage:** `docker compose stop notification-api notification-consumer`; confirm both are not running.
4. **Function matrix during the outage, all through the web ingress:**
   - unaffected: every consultation call returns 200 with a body equal to the baseline; register, login,
     ticket-type list and a ticket purchase (real payment simulator) succeed; core and ticketing readiness 200.
   - affected: notification inbox, subscriptions and preferences return 502/503/504 with
     `error.code == DEPENDENCY_UNAVAILABLE` within the nginx bound — visible, bounded, never a hang.
   - event retention: the purchase's `TicketPurchased` outbox row is published by the relay and waits in the
     durable `notification-service.events` queue (messages >= 1, no consumer).
5. **Recovery:** `docker compose start` both services; notification readiness returns 200, the queue drains,
   and the passenger's inbox shows exactly one notification whose `eventId` is the purchase event.
6. Evidence: one JSON file with the matrix, timings (recorded, not asserted), queue depths and container states.
   Secrets and tokens are redacted / never written.

Request timeouts are 15 s per call; the check fails on any timeout, so a hang counts as a failure.
