# Operations runbook: alerts and diagnosis (NFR-072)

What each alert in [`observability/prometheus/alerts.yml`](../../observability/prometheus/alerts.yml) means, how to
confirm it, likely causes and how to recover, plus how to follow one request across services. Evidence that these
steps work: [nfr-072-failure-detection.md](../testing/nfr-072-failure-detection.md).

## Where the signals are

| Signal | Where | Notes |
|---|---|---|
| Prometheus UI and API | `http://127.0.0.1:<port>` of the Prometheus container; `/alerts`, `/api/v1/alerts`, `/api/v1/query?query=…`, `/api/v1/query_range` | Config `observability/prometheus/prometheus.yml`: 10 s scrape (8 s timeout), 5 s evaluation, retention `--storage.tsdb.retention.time=7d` |
| Service metrics | `GET /metrics` on core, ticketing, notification, payment-sim (port 8000) | django-prometheus HTTP families; `outbox_*` (core, ticketing) and `notification_*` gauges (MET-126) |
| Liveness / readiness | `GET /health/live` (process), `GET /health/ready` (database; body names the failed dependency) | Readiness 503 body: `{"status": "unavailable", "dependency": "database"}` |
| RabbitMQ | `rabbitmq:15692/metrics`, per queue `/metrics/detailed?family=queue_coarse_metrics` | Port not published; reachable on the stack network |
| Web (nginx) | `web:8080/metrics/nginx` (stub_status), exported by nginx-prometheus-exporter | Private networks only |
| Logs | `docker logs` / `docker compose logs` (local), `docker service logs metro_<service>` (Swarm) | Structured JSON with `correlation_id` (NFR-070) |

Command conventions below:
- **Local MET-83 stack:** `P=<compose project>` and `dc="docker compose -p $P -f tests/system/distributed-architecture.compose.yml"`. In-container probes run Python against `localhost:8000`, because the local stack accepts only `Host: localhost`.
- **Dev Swarm:** use `docker service ps metro_<service>` and `docker service logs metro_<service>` instead.

Read a metric from the shell, for example:

```bash
curl -s "http://127.0.0.1:$PROM_PORT/api/v1/query" --data-urlencode 'query=outbox_metrics_available'
```

## ServiceDown

- **Meaning:** Prometheus could not scrape one job for 30 s. The label `job` names the component (`core-backend`,
  `ticketing-service`, `notification-service`, `payment-sim`, `rabbitmq`, `rabbitmq-queues`, `web-nginx`).
- **Confirm:**
  - `up{job="<job>"}` is 0, and `/api/v1/targets` gives the scrape error.
  - `$dc ps <service>` (or `docker service ps metro_<service>`) shows whether the container is running or restarting.
  - `$dc exec <service> python -c "import urllib.request as u;print(u.urlopen('http://localhost:8000/health/live').status)"`.
- **Likely causes:** the container exited (`$dc logs --tail 100 <service>`, look for a traceback or an OOM kill);
  a crash loop on start-up (bad config, missing secret); the scrape path itself is broken (metrics-gateway or
  nginx-exporter down: then several jobs are down together).
- **Recover:**
  - Local: `$dc up -d --no-deps <service>`. Swarm: `docker service update --force metro_<service>`.
  - If it fails again, fix the cause shown in the logs and redeploy (NFR-003, `docs/testing/nfr-003-independent-components.md`).

## HighErrorRate

- **Meaning:** more than 5 % of the job's HTTP responses were 5xx over 2 minutes, for 1 minute.
- **Confirm:**
  - Which views fail: `sum by (view, status) (rate(django_http_responses_total_by_status_view_method_total{job="<job>",status=~"5.."}[5m]))`.
  - Then the logs for that service: `$dc logs --since 10m <service> | grep -i '"level": *"error"'`. Each error line carries `correlation_id`; follow it (last section).
- **Likely causes:**
  - a dependency is down (a 5xx such as `503 DEPENDENCY_UNAVAILABLE`, or `500 INTERNAL_ERROR` when a database
    error is not mapped): check `OutboxMetricsUnavailable` and `ServiceDown`;
  - a payment-sim timeout (NFR-012): `502`/`504` on purchases;
  - a code defect: `500`, with a traceback logged with the same `correlation_id`.
- **Recover:**
  - fix or restore the dependency;
  - for a defect, roll back the service image (`docker service rollback metro_<service>`) and open an issue with
    the `correlation_id`; if a whole deployment is wrong, roll the stack back to the last known good
    ([smoke-checks-and-rollback.md](../deploy/smoke-checks-and-rollback.md)).

## OutboxBacklog

- **Meaning:** the oldest `PENDING` outbox event of core or ticketing is more than 2 minutes old, so its events
  (TicketPurchased, TicketValidated, disruption changes) are not reaching RabbitMQ.
- **Confirm:**
  - `outbox_events_pending{job="<job>"}` and `outbox_oldest_pending_age_seconds{job="<job>"}` keep growing.
  - Relay state: `$dc ps relay core-relay`; relay logs: `$dc logs --since 10m relay | grep outbox_`. Look for
    `outbox_relay_connection_failed`, `outbox_event_publish_failed` and `outbox_event_unconfirmed_or_unroutable`.
  - The broker: `ServiceDown{job="rabbitmq"}`.
- **Likely causes:**
  - the relay is stopped or crash-looping;
  - RabbitMQ is down;
  - an unroutable event: a queue or binding is missing, so the broker returns the message.
- **Recover:**
  - Start the relay: `$dc up -d --no-deps relay`, or `core-relay`.
  - Restore RabbitMQ.
  - The relay republishes pending rows with the same `event_id`, and consumers deduplicate (NFR-013). Do not edit
    outbox rows by hand.

## OutboxMetricsUnavailable

- **Meaning:** the service process is running and scraped, but its metrics query against **its own database**
  failed for 30 s:
  - `outbox_metrics_available` = 0 for core or ticketing;
  - `notification_metrics_available` = 0 for notification.

  The `job` label names the service whose database is unavailable.
- **Confirm:**
  - `$dc exec <service> python -c "import urllib.request as u,urllib.error as e
try: print(u.urlopen('http://localhost:8000/health/ready').read())
except e.HTTPError as x: print(x.code, x.read())"` answers 503 with body `{"status": "unavailable", "dependency": "database"}`.
  - The database container: `$dc ps <service>-db`, then `$dc exec <service>-db pg_isready -U <db user>`.
  - Service logs around the failure: `$dc logs --since 10m <service>`. Requests made meanwhile fail with a 5xx.
    In the exercise, `GET /api/ticketing/v1/ticket-types` answered `500 INTERNAL_ERROR`, and the log line
    `unexpected_failure` carried its `correlation_id` and the database traceback.
- **Likely causes:** the database container is stopped or restarting; the disk is full; a wrong or rotated database
  password secret; a network partition.
- **Recover:**
  - Start or restore the database: `$dc start <service>-db`. Swarm: `docker service ps metro_<service>-db`, then
    `docker service update --force metro_<service>-db`.
  - The API needs no restart: readiness returns 200 once the database answers, and the alert resolves after the
    next evaluation.

## NotificationFailures

- **Meaning:** `FAILED` notification records rose in the last 10 minutes; the `channel` label says which channel.
- **Confirm:**
  - `notification_records{status="FAILED"}` by `channel`.
  - Logs: `$dc logs --since 15m notification-consumer | grep notification_delivery_failed`. Each line carries
    `event_id` and `correlation_id`.
- **Likely causes:** the SMTP server is unreachable or rejecting mail (the email channel; dev has no SMTP service
  yet); a recipient-data problem in one event.
- **Recover:**
  - Fix the channel.
  - FAILED records are retried on redelivery, with the attempt count increased (NFR-013, FR-066). Email cannot be
    exactly-once after an uncertain send (principle 2).
  - Watch that `notification_records{status="FAILED"}` stops rising.

## QueueBacklog

- **Meaning:** a RabbitMQ queue (dead-letter queues excluded) has held messages for 30 s, so its consumer is not
  draining it. The `queue` label names it: `notification-service.events` is drained by `notification-consumer`, and
  the occupancy queue by occupancy's consumer.
- **Confirm:**
  - `rabbitmq_detailed_queue_messages{queue="<queue>"}` stays above 0.
  - `$dc ps notification-consumer` shows the consumer is not running.
  - Its logs: `$dc logs --since 10m notification-consumer`, for `notification_consumer_connection_lost` or a
    traceback.
  - On the producer side, the relay logs show that the event was published (`outbox_event_published`, with
    `correlation_id`).
- **Likely causes:** the consumer is stopped or crash-looping; its database is down (check
  `OutboxMetricsUnavailable{job="notification-service"}`); a poison message being retried. Poison messages end in
  the `.dlq` queue and are not counted by this alert.
- **Recover:**
  - Start the consumer: `$dc up -d --no-deps notification-consumer`, or `docker service update --force …` in Swarm.
  - The queue drains, and duplicates are absorbed by the inbox (NFR-013).
  - Verify that `rabbitmq_detailed_queue_messages` returns to 0 and that the alert resolves.

## DeadLetterRetained

- **Meaning:** a consumer gave up on at least one event and kept it in its dead-letter queue for at least 1 minute
  (NFR-016). The event is not lost, but its effect (an occupancy estimate, a passenger notification) is not applied
  until it is replayed. `notification-service.events.dlq` belongs to `notification-consumer`;
  `occupancy-service.events.dlq` to `occupancy-consumer` (`deploy/compose/compose.yml`). Design:
  [dead-letter-recovery](../../.ai/sdd/specs/dead-letter-recovery/design.md).
- **When an event is dead-lettered:** occupancy, on a poison message (malformed or contract-invalid) or after 3
  retries (1 s, 5 s, 15 s); notification, on its first failure (it has no retry queues).
- **Inspect (removes nothing):** run the command in the consumer's container, which has the broker credentials.
  `occupancy-consumer` is not in the MET-83 stack: there, use `docker compose -f deploy/compose/compose.yml` in place
  of `$dc`; in Swarm, `docker exec` into the consumer service's task.

  ```bash
  $dc exec notification-consumer python manage.py dead_letters list
  ```

  One JSON line per event: `eventId`, `type`, `producer`, `correlationId`, `routingKey`, `errorType`,
  `errorMessage`, `failedAt`, `failureQueue`, `retries`, `replayCount`, the broker's `brokerDeaths`, and the body's
  size and SHA-256. Add `--show-payload` to see the body; it may contain passenger identifiers, so do not paste it
  into tickets or chat. Follow `correlationId` in the logs (next section) to find the full traceback, logged as
  `occupancy_retries_exhausted_dead_lettered`, `occupancy_poison_message_dead_lettered` or
  `event_consumption_failed_nacking_to_dlq`. Entries without `errorType` were dead-lettered by the broker fallback
  (or before MET-95); their `brokerDeaths` still names the queue, reason and time.
- **Likely causes:** a dependency the handler needs was down longer than the retries (database, core-backend for
  occupancy trip reconciliation); a producer published an event that breaks the contract; a code defect.
- **Recover:**
  1. Fix the cause first: restore the dependency, or deploy the fix. Replaying before that sends the event straight
     back to the DLQ.
  2. Replay selected events, or every inspected one:

     ```bash
     $dc exec notification-consumer python manage.py dead_letters replay --event-id <eventId>
     ```

     ```bash
     $dc exec occupancy-consumer python manage.py dead_letters replay --all --limit 200
     ```

     A replay goes only to that consumer's own queue, with a fresh retry budget. It leaves the DLQ only after the
     broker confirms the copy; the command exits non-zero and keeps any message it could not replay.
  3. Re-run `dead_letters list`. An event that failed again is back with `replayCount` increased: investigate it,
     do not loop replays. Replaying an event that was already applied, or the same event twice, has no further
     effect (inbox deduplication by `eventId`).
  4. Verify that the effect exists (the passenger's inbox entry, the trip's occupancy estimate) and that the alert
     resolves.
- **Not covered:** a contract-invalid event stays invalid on replay. Leave it in the DLQ and fix the producer;
  removing it (RabbitMQ management UI, "Purge" or "Get messages" with ack) is a team decision, because the event is
  then gone. Events a producer could not publish never reach a DLQ: they stay `PENDING` in its `outbox_event`
  table (see [OutboxBacklog](#outboxbacklog)).

## Follow one request across services (correlation_id)

Every HTTP request carries `X-Correlation-Id`, which is generated if missing. It is bound to every log line of that
request, forwarded on outbound HTTP calls (ticketing → payment-sim), stored on outbox events and logged again by the
consumer (NFR-070, [nfr-070-correlated-logs.md](../testing/nfr-070-correlated-logs.md)). **payment-sim does not log
it:** it has no correlation middleware, so it shows no line for the id. In the exercise, the purchase id was found in
ticketing-api (2 lines), the relay (1) and notification-consumer (2), and in payment-sim (0).

1. Take the id from the failing response (`X-Correlation-Id` header, or `correlationId` in the JSON error body), or
   from an alert's log search.
2. Search every component for it:

   ```bash
   for s in ticketing-api payment-sim relay notification-consumer notification-api core-api core-relay; do
     echo "== $s"; $dc logs --no-log-prefix --since 1h "$s" 2>/dev/null | grep -F '<id>'
   done
   ```

   In Swarm: `docker service logs --raw --since 1h metro_<service> | grep '<id>'`.
3. Read the lines in time order. The first error line is usually the cause, and later services show the effect.
   Typical shape for a purchase:
   - ticketing request lines;
   - relay `outbox_event_published`;
   - notification-consumer lines for the same id (for example `inbox_event_recorded`).

Logs are not centralised yet (no Loki), so use `docker logs` per container, which keeps logs while the container
exists. Prometheus keeps metrics for the configured retention (7 days).
