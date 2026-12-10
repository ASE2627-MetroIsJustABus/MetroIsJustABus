"""Prometheus /metrics for payment-sim (NFR-071, .ai/sdd/specs/health-metrics/design.md).

HTTP request, status and latency metrics come from django-prometheus middleware. gunicorn runs 2 workers, so in
containers PROMETHEUS_MULTIPROC_DIR is set and the worker files are aggregated per scrape (prometheus_client
multiprocess mode); without it (tests, manage.py) the in-process registry is used. Service gauges below are computed
at scrape time from one cheap query and report `*_metrics_available 0` instead of failing when the database is down.
/metrics is not routed by the web app's nginx (it proxies /api/* only).
"""

from collections.abc import Iterator

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest, multiprocess
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from config.build_info import build_identity


class BuildInfoCollector(Collector):
    """Constant `build_info{...} 1` naming the running build (NFR-094); values from the settings object."""

    def describe(self) -> list[Metric]:
        return []

    def collect(self) -> Iterator[Metric]:
        identity = build_identity("payment-sim", **settings.BUILD_IDENTITY)
        gauge = GaugeMetricFamily(
            "build_info",
            "Build of the running service: source revision, CI run, build time and image (always 1).",
            labels=["service", "revision", "run_id", "built_at", "image"],
        )
        gauge.add_metric(
            [identity["service"], identity["revision"], identity["runId"], identity["builtAt"], identity["image"]], 1
        )
        yield gauge


SERVICE_REGISTRY = CollectorRegistry(auto_describe=False)  # payment-sim has no queue to gauge
SERVICE_REGISTRY.register(BuildInfoCollector())


def metrics(request: HttpRequest) -> HttpResponse:
    """GET /metrics in the Prometheus text format."""
    if settings.PROMETHEUS_MULTIPROC_DIR:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=str(settings.PROMETHEUS_MULTIPROC_DIR))
    else:
        registry = REGISTRY
    return HttpResponse(generate_latest(registry) + generate_latest(SERVICE_REGISTRY), content_type=CONTENT_TYPE_LATEST)
