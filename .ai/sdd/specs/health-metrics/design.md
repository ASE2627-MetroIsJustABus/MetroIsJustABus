# Design — Health endpoints and basic metrics (NFR-071, MET-126)

NFR-071 (Must): every component exposes a health endpoint and basic metrics (request rate, errors, latency, queue
depth where applicable). Tooling per [tech-stack.md](../../steering/tech-stack.md): django-prometheus on `/metrics`,
Prometheus scraping, RabbitMQ's built-in Prometheus endpoint. Evidence:
[docs/testing/nfr-071-health-metrics.md](../../../docs/testing/nfr-071-health-metrics.md).

## Endpoints

| Component | Health | Metrics | Queue depth |
|---|---|---|---|
| core-backend | `/health/live`, `/health/ready` (DB) | `/metrics` | `outbox_*` gauges |
| ticketing-service | same | `/metrics` | `outbox_*` gauges |
| notification-service | same | `/metrics` | `notification_records{status,channel}` |
| payment-sim | `/health/live`, `/health/ready` (SQLite DB; before MET-126 ready did not check it) | `/metrics` | none (no queue) |
| web (nginx) | `/health/live`, `/health/ready` | `/metrics/nginx` (`stub_status`, private networks only) | — |
| RabbitMQ | broker's own | `:15692/metrics`, per queue `:15692/metrics/detailed?family=queue_coarse_metrics` | `rabbitmq_detailed_queue_messages{queue}` |

Readiness checks only the service's own database. The broker is decoupled through the outbox, so it is not part of
readiness. Operators tell "dependency unavailable" (live 200, ready 503 with `"dependency": "database"`) from "instance
down" (live fails or times out).

## Metric names

- **HTTP (django-prometheus middleware):**
  - request rate: `django_http_requests_total_by_view_transport_method_total`;
  - errors (4xx/5xx by `status`): `django_http_responses_total_by_status_view_method_total`;
  - latency histogram: `django_http_requests_latency_seconds_by_view_method_bucket` (`_sum`, `_count`);
  - also exceptions: `django_http_exceptions_total_by_type_total`.
- **Outbox:**
  - `outbox_events_pending`;
  - `outbox_oldest_pending_age_seconds` (0 when none);
  - `outbox_metrics_available` (1/0).
- **Notification:**
  - `notification_records{status="PENDING"|"FAILED", channel}`;
  - `notification_metrics_available` (1/0).

## Collectors

- Service gauges come from a custom collector in a separate `CollectorRegistry`. It runs one aggregate query at scrape
  time, has no database access at registration (`describe()` returns nothing), and on `DatabaseError` reports
  `*_metrics_available 0` instead of failing the scrape.
- gunicorn runs **2 workers** in every service image. The Dockerfiles set
  `PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus-multiproc`, read through `config/env.py`. `config/gunicorn.py` empties it
  when the master starts and marks dead workers. `/metrics` aggregates the worker files with `MultiProcessCollector`
  and appends the service registry. Without the variable (tests, `manage.py`) the in-process registry is used.
- `PROMETHEUS_EXPORT_MIGRATIONS = False`: no database access at start-up.

## Exposure rules

- `/metrics` is served on the service port only. The web app's nginx proxies `/api/*` only, so `/metrics` is never
  reachable through it.
- **Open finding:** `deploy/stack/dev.yml` has no Traefik and publishes the API ports directly (core 8001,
  ticketing 8000, notification 8002). `/metrics` is therefore reachable wherever those ports are reachable.
  Restricting it needs an infrastructure decision: an ingress that routes `/api/*` only, a firewall, or a scrape
  token.
- RabbitMQ port 15692 is not published in any compose or stack file.
- nginx `stub_status` allows 127.0.0.1, 10/8, 172.16/12 and 192.168/16 and denies everyone else.

## Out of scope

- **validator-sim and disruption-sim** are CLI tools, not running services.
- **Outbox relays and the notification consumer** have no HTTP. Their health shows through `outbox_*` gauges, RabbitMQ
  queue depth and container restarts.
- **nginx `stub_status`** gives connection and request counts only; no error rate or latency.

## Tasks

1. Add django-prometheus, middleware and `/metrics` to the four Django services; update uv.lock where committed. Done.
2. Add the outbox and notification collectors, unavailable-safe. Done.
3. Add gunicorn multiprocess config in the Dockerfiles, and `--config` in dev.yml's core-backend command. Done.
4. Make payment-sim readiness check its database. Done.
5. nginx `stub_status` for private networks; document RabbitMQ's plugin and not publishing 15692. Done.
6. NFR-071 tests per service, and a live check on the MET-83 stack. Done.
7. Decide how `/metrics` is restricted on the dev/prod VMs (ingress/firewall/token). Open.
8. Prometheus scrape configuration and dashboards (`infra/observability`, NFR-072). Open.
