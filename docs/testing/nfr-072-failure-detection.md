# NFR-072: detecting and diagnosing the failure of a single component

NFR-072 says: "Monitoring shall be configured so failures can be detected and diagnosed, including the failure of a
single component."

This page covers four things:
- what is monitored and the alert rules, with their unit tests;
- a live fault-injection exercise on the local MET-83 stack: inject, alert, diagnose with retained telemetry and
  logs, recover, resolve;
- the limitations;
- the runbook used for diagnosis: [docs/operations/runbook.md](../operations/runbook.md) (MET-127, 2026-12-08).

## What is monitored

| Component | Signal | How Prometheus gets it |
|---|---|---|
| core-backend, ticketing-service, notification-service, payment-sim | `up`; django-prometheus HTTP request/response/latency families; `outbox_metrics_available`, `outbox_events_pending`, `outbox_oldest_pending_age_seconds` (core, ticketing); `notification_metrics_available`, `notification_records{status,channel}` (MET-126) | `GET /metrics` through `metrics-gateway` (nginx). It sends `Host: localhost`, because the local stack's `ALLOWED_HOSTS` accepts nothing else. |
| RabbitMQ | broker metrics; per-queue `rabbitmq_detailed_queue_messages` | built-in plugin on `rabbitmq:15692` (`/metrics`, `/metrics/detailed?family=queue_coarse_metrics`) |
| web (nginx) | connections and requests | `stub_status` at `web:8080/metrics/nginx`, via `nginx-prometheus-exporter` |
| any service, on demand | `/health/live`, `/health/ready` (the body names the failed dependency) | probed during diagnosis ([runbook](../operations/runbook.md)) |
| any service | structured JSON logs with `correlation_id` (NFR-070) | `docker logs` during diagnosis |

Configuration, all under [`observability/prometheus/`](../../observability/prometheus/):
- [`prometheus.yml`](../../observability/prometheus/prometheus.yml): scrape every 10 s with an 8 s timeout,
  evaluate every 5 s. Retention is set with the flag `--storage.tsdb.retention.time=7d`.
- [`alerts.yml`](../../observability/prometheus/alerts.yml): the alert rules.
- [`alerts.test.yml`](../../observability/prometheus/alerts.test.yml): their unit tests.
- [`metrics-gateway.conf`](../../observability/prometheus/metrics-gateway.conf): the scrape gateway.

Images, pinned by tag: `prom/prometheus:v3.5.0`, `nginx:1.27-alpine`, `nginx/nginx-prometheus-exporter:1.4.2`.

## Alerts

| Alert | Expression (short) | For | Names the component by | Runbook |
|---|---|---|---|---|
| ServiceDown | `up == 0` | 30 s | `job` | [link](../operations/runbook.md#servicedown) |
| HighErrorRate | 5xx / all responses > 5 % over 2 min, per `job` | 1 min | `job` | [link](../operations/runbook.md#higherrorrate) |
| OutboxBacklog | `outbox_oldest_pending_age_seconds > 120` | 1 min | `job` | [link](../operations/runbook.md#outboxbacklog) |
| OutboxMetricsUnavailable | `outbox_metrics_available == 0` or `notification_metrics_available == 0` (the service's database is unavailable) | 30 s | `job` | [link](../operations/runbook.md#outboxmetricsunavailable) |
| NotificationFailures | FAILED records above their 10-minute minimum | — | `channel` | [link](../operations/runbook.md#notificationfailures) |
| QueueBacklog | `rabbitmq_detailed_queue_messages{queue!~".*\.dlq"} > 0` | 30 s | `queue` | [link](../operations/runbook.md#queuebacklog) |

`promtool` 3.5.0 results (`docker run --entrypoint promtool prom/prometheus:v3.5.0 …`):
- `check config prometheus.yml`: SUCCESS (1 rule file, 6 rules).
- `check rules alerts.yml`: SUCCESS (6 rules).
- `test rules alerts.test.yml`: SUCCESS. There is one test per alert, and each checks that the alert is silent
  before the failure, fires with the expected labels and annotations, and resolves after recovery. The
  OutboxMetricsUnavailable and QueueBacklog tests also check that only the failed component is named: the healthy
  notification gauge and the non-empty dead-letter queue raise nothing.

## Exercise

Run with
`uv run tests/system/run_failure_detection.py --out docs/testing/nfr-072-failure-detection/final`.

The script uses the existing MET-83 runner, `run_distributed_architecture.demonstrate()`, through its
`after(project)` hook. The runner builds the stack and runs its browser purchase flow first. Then the script starts
Prometheus, `metrics-gateway` and `nginx-exporter` on the stack network, waits for all targets, injects two
failures, and removes the three containers at the end. Prometheus answers are read from `/api/v1/alerts`,
`/api/v1/query` and `/api/v1/query_range`, and the series around each failure are saved as the retained telemetry.

Evidence: [`final/results.json`](nfr-072-failure-detection/final/results.json), project `met83-e6e0ac828cb8`, base
revision `b958ae1`. No alerts were firing at baseline or at the end. All 8 targets were up 12.1 s after Prometheus
started.

### (a) ticketing database stopped

| Time (UTC) | Step | Observed |
|---|---|---|
| 20:09:23.514 (+0 s) | **Inject**: `docker stop` on the `ticketing-db` container | — |
| right after the stop (time not recorded) | Request with `X-Correlation-Id: nfr072-db-abd12c6b` through web | `500 INTERNAL_ERROR`, body with the same `correlationId` |
| 20:09:38.418 (+14.9 s) | **Alert pending** | `OutboxMetricsUnavailable{job="ticketing-service"}` |
| 20:10:06.653 (+43.1 s) | **Alert firing** | It was the only firing alert. ServiceDown did not fire, because `up{job="ticketing-service"}` stayed 1: the process was running. |
| +43 s | **Diagnose** (runbook § OutboxMetricsUnavailable) | `outbox_metrics_available` was 0 for ticketing-service and 1 for core-backend. `up` was 1 for all four APIs. ticketing `/health/ready` answered `503 {"status": "unavailable", "dependency": "database"}`. The `ticketing-db` container was `exited`. The ticketing log line `unexpected_failure` carried `correlation_id: nfr072-db-abd12c6b` and the database connection traceback. |
| 20:10:12.674 (+49.2 s) | **Recover**: `docker start` on the container | ticketing `/health/ready` was 200 again 0.9 s later |
| 20:10:28.416 (+64.9 s) | **Alert resolved** | 14.1 s after recovery |

Retained telemetry: `outbox_metrics_available`, `up` and `ALERTS` from 30 s before the injection to the resolution.
`ALERTS` shows the alert pending from +15 s to +40 s and firing from +45 s to +60 s.

### (b) notification consumer stopped

| Time (UTC) | Step | Observed |
|---|---|---|
| 20:10:28.610 (+0 s) | **Inject**: `docker stop` on the `notification-consumer` container | — |
| right after the stop (time not recorded) | A real purchase through web: a throw-away passenger registered and logged in, then a purchase with `X-Correlation-Id: nfr072-queue-abd12c6b` and payment token `sim_approve` | `201`, purchase `0fe3374e-9d60-467b-86ba-30e84697c019` |
| 20:10:43.436 (+14.8 s) | **Alert pending** | `QueueBacklog{queue="notification-service.events"}` |
| 20:11:11.610 (+43.0 s) | **Alert firing** | the only firing alert |
| +43 s | **Diagnose** (runbook § QueueBacklog) | `rabbitmq_detailed_queue_messages` was 1 for `notification-service.events` and 0 for the other queues and DLQs. The consumer container was `exited`. The relay log had `outbox_event_published` for `TicketPurchased` with the same `correlation_id`. |
| 20:11:12.557 (+43.9 s) | **Recover**: `docker start` on the consumer | — |
| 20:11:33.131 (+64.5 s) | **Alert resolved** | 20.2 s after recovery; the queue was back to 0 |

Following the purchase by `correlation_id` after recovery gave:
- ticketing-api: 2 lines;
- relay: 1 line (`outbox_event_published`);
- notification-consumer: 2 lines;
- payment-sim: **0 lines**. payment-sim has no correlation middleware, so the id stops there (gap below);
- notification-api: 0 lines, as expected (it does not take part in a purchase).

### Attempt 1 (kept as evidence)

[`attempt-1/results.json`](nfr-072-failure-detection/attempt-1/results.json) used a 5 s scrape interval with a 4 s
timeout, and the gateway's read timeout was 4 s too.
- With the ticketing database stopped, the ticketing `/metrics` scrape waits for the database connect timeout (5 s),
  so scrapes timed out intermittently. `up{job="ticketing-service"}` flapped (0 at +35, +55, +65 … +105 s).
- Each missing sample restarted the 30 s `for`. OutboxMetricsUnavailable went pending at +4 s but fired only at
  +143.9 s, and ServiceDown went pending without ever firing.
- The fix, which the final run uses: a scrape timeout of 8 s, longer than the database connect timeout; a 10 s
  interval; and a 9 s gateway read timeout.
- Scenario (b) behaved the same in both runs.

## Limitations and follow-ups

- **Local stack only.**
  - Prometheus, the gateway and the exporter are started by the exercise. They are not in `deploy/stack/dev.yml`.
    Adding them to dev is a follow-up after MET-147, which adds RabbitMQ and web to dev.
  - In dev Swarm the service names are in `ALLOWED_HOSTS`, so the APIs can be scraped directly, without
    `metrics-gateway`.
- **No Grafana, no Loki, no paging.** Alerts are visible only in Prometheus (`/alerts`, the API). There is no
  Alertmanager or notification channel. Logs are read per container with `docker logs`; they are not centralised
  or retained beyond the container.
- **Readiness is not scraped.** `/health/ready` is probed during diagnosis. The database signal Prometheus alerts on
  is `*_metrics_available`.
- **Findings, with no change here (service code is out of scope):**
  - during the database outage, `GET /api/ticketing/v1/ticket-types` answered `500 INTERNAL_ERROR` rather than
    `503 DEPENDENCY_UNAVAILABLE`;
  - payment-sim does not log `correlation_id`.
- **Not exercised live:** HighErrorRate, OutboxBacklog and NotificationFailures. They are covered by the promtool
  unit tests only.
- **The stack image builds** come from the runner's snapshot of this checkout.
