"""Prometheus /metrics for payment-sim (NFR-071, .ai/sdd/specs/health-metrics/design.md).

HTTP request, status and latency metrics come from django-prometheus middleware. gunicorn runs 2 workers, so in
containers PROMETHEUS_MULTIPROC_DIR is set and the worker files are aggregated per scrape (prometheus_client
multiprocess mode); without it (tests, manage.py) the in-process registry is used. Service gauges below are computed
at scrape time from one cheap query and report `*_metrics_available 0` instead of failing when the database is down.
/metrics is not routed by the web app's nginx (it proxies /api/* only).
"""

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest, multiprocess

SERVICE_REGISTRY = CollectorRegistry(auto_describe=False)  # payment-sim has no queue to gauge


def metrics(request: HttpRequest) -> HttpResponse:
    """GET /metrics in the Prometheus text format."""
    if settings.PROMETHEUS_MULTIPROC_DIR:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=str(settings.PROMETHEUS_MULTIPROC_DIR))
    else:
        registry = REGISTRY
    return HttpResponse(generate_latest(registry) + generate_latest(SERVICE_REGISTRY), content_type=CONTENT_TYPE_LATEST)
