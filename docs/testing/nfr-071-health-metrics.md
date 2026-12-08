# NFR-071 — Health endpoints and basic metrics (MET-126)

Linear: [MET-126](https://linear.app/metroisjustabus-ase/issue/MET-126). Design:
[.ai/sdd/specs/health-metrics/design.md](../../.ai/sdd/specs/health-metrics/design.md). Branch
`MET-126-health-metrics`, base `origin/main` `8aa5302`. Run on 2026-12-07 (UTC), developer laptop (Windows 11,
Docker 29.9.3), disposable local MET-83 Compose stack — **not** the dev VM or production.

## Endpoints

| Component | Health | Metrics | Queue-depth source |
|---|---|---|---|
| core-backend | `/health/live`, `/health/ready` (database) | `/metrics` | `outbox_events_pending`, `outbox_oldest_pending_age_seconds` |
| ticketing-service | same | `/metrics` | same outbox gauges |
| notification-service | same | `/metrics` | `notification_records{status="PENDING"|"FAILED",channel}` |
| payment-sim | `/health/live`, `/health/ready` (SQLite database, new in MET-126) | `/metrics` | none, nothing queues |
| web (nginx) | `/health/live`, `/health/ready` | `/metrics/nginx` (`stub_status`, private networks only) | — |
| RabbitMQ | broker | `:15692/metrics`; per queue `:15692/metrics/detailed?family=queue_coarse_metrics` | `rabbitmq_detailed_queue_messages{queue}` |
| outbox relays, notification consumer | no HTTP | — | outbox gauges and RabbitMQ queue depth; restarts in Docker |
| validator-sim, disruption-sim | CLI tools, not services | — | — |

HTTP metrics from django-prometheus:
- request rate: `django_http_requests_total_by_view_transport_method_total`;
- errors by status: `django_http_responses_total_by_status_view_method_total`;
- latency histogram: `django_http_requests_latency_seconds_by_view_method_*`.

## Telling "dependency unavailable" from "instance down"

| Symptom | Meaning |
|---|---|
| `/health/live` 200, `/health/ready` 503 `{"status":"unavailable","dependency":"database"}` | The instance runs; its database is unavailable. Restart does not help; fix the database. `/metrics` still answers, with `outbox_metrics_available 0` (or `notification_metrics_available 0`) and a rising count of `status="503"` responses for the ready view. |
| `/health/live` fails or times out | The instance itself is down or hung; the orchestrator restarts it. |

Readiness checks only the service's own database; RabbitMQ is not part of it (events wait in the outbox).

## How it was checked

```bash
uv run tests/system/run_health_metrics.py --out docs/testing/nfr-071-health-metrics
```

The script builds and starts the MET-83 stack (its browser scenario passes first), probes each service from inside
its container on `localhost:8000` (as a scraper on the internal network would), probes the web app through its
published port, then stops and restarts the ticketing database. Raw results:
[nfr-071-health-metrics/results.json](nfr-071-health-metrics/results.json) (20:36:41–20:37:13 UTC).

## Results

**Healthy stack (all four Django services):**
- `/health/live` 200 and `/health/ready` 200;
- `/metrics` 200, with the request, status and latency families present;
- 4 multiprocess files per container.

| Check | Result |
|---|---|
| Outbox gauges (core, ticketing) after the MET-83 purchase was relayed | available 1, pending 0, oldest age 0 |
| Notification gauge | available 1, PENDING 0, FAILED 0 |
| Multiprocess aggregation (ticketing, 2 workers) | live-view requests 5 → 20 more requests → **25 in 5 consecutive scrapes** (not per worker) |
| Web `/metrics` | 200 **HTML** (the app's index page): no backend metrics through nginx |
| Web `/metrics/nginx` from the host (Docker bridge, private) | 200: `Active connections: 1`, accepts/handled/requests `20 20 35` |
| Web `/metrics/nginx` from a non-allowed address | 403 (checked separately with the web image's nginx, allow list without the bridge range) |
| RabbitMQ `:15692/metrics` from the stack network | aggregated metrics present |
| RabbitMQ per-queue depth | `notification-service.events` 0, `notification-service.events.dlq` 0 |

**Ticketing database stopped:**

| Check | Result |
|---|---|
| ticketing `/health/live` | **200** in 0.04 s |
| ticketing `/health/ready` | **503** `{"status": "unavailable", "dependency": "database"}` in 3.83 s (name resolution of the stopped container) |
| ticketing `/metrics` | **200**, `outbox_metrics_available 0`, outbox gauges omitted |
| Error counter | `django_http_responses_total_by_status_view_method_total{status="503",view="common.health.ready"} 2` |
| Other services' readiness | core 200, notification 200, payment-sim 200 |
| After `docker start` of the database | ready 200 after 1.9 s; `outbox_metrics_available 1`, pending 0 |

## Automated tests (`@pytest.mark.req("NFR-071")`)

| Component | Module | Tests |
|---|---|---|
| core-backend | `common/tests/test_nfr071_health_metrics.py` | 5 |
| ticketing-service | `common/tests/test_nfr071_health_metrics.py` | 5 |
| notification-service | `common/tests/test_nfr071_health_metrics.py` | 4 |
| payment-sim | `payments/tests/test_nfr071_health_metrics.py` | 2 |

They cover:
- metrics families after a request, including a 404;
- outbox gauges with 2 PENDING rows (1 old, 1 new) plus a PUBLISHED row that is not counted, and zero when none;
- notification gauge by status and channel;
- database down (`connection.ensure_connection` raising): ready 503 with `dependency`, live 200, metrics 200 with `*_metrics_available 0`;
- the multiprocess path, with an empty `PROMETHEUS_MULTIPROC_DIR`.

## Limitations

- **`/metrics` exposure on the dev VM is not restricted.** `deploy/stack/dev.yml` has no Traefik and publishes the
  API ports directly (core 8001, ticketing 8000, notification 8002), so `/metrics` is reachable wherever those ports
  are. The web app's nginx does not proxy it. Restricting it (ingress routing `/api/*` only, firewall or scrape
  token) is an open infrastructure decision.
- **nginx `stub_status`** gives connection and request counts only: no error rate, no latency.
- **Relays and the consumer** have no HTTP endpoint; their health is visible only through the outbox gauges,
  RabbitMQ queue depth and container restarts.
- **RabbitMQ** is not in `deploy/stack/dev.yml` yet (MET-147). The plugin is the image default, checked on the
  local stack only.
- **No Prometheus server, scrape configuration or dashboards are set up** (NFR-072, `infra/observability`).
- **Local stack only**; the dev VM and production were not checked.
