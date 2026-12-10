"""Prometheus /metrics for ticketing-service (NFR-071, .ai/sdd/specs/health-metrics/design.md).

HTTP request, status and latency metrics come from django-prometheus middleware. gunicorn runs 2 workers, so in
containers PROMETHEUS_MULTIPROC_DIR is set and the worker files are aggregated per scrape (prometheus_client
multiprocess mode); without it (tests, manage.py) the in-process registry is used. Service gauges below are computed
at scrape time from one cheap query and report `*_metrics_available 0` instead of failing when the database is down.
/metrics is not routed by the web app's nginx (it proxies /api/* only).
"""

from collections.abc import Iterator

from django.conf import settings
from django.db import DatabaseError
from django.db.models import Count, Min
from django.http import HttpRequest, HttpResponse
from metro_common.build_info import build_identity
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest, multiprocess
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from common.clock import Clock, default_clock
from config.env import env
from outbox.models import OutboxEvent


class OutboxCollector(Collector):
    """Queue depth of the transactional outbox: PENDING rows and the age of the oldest one."""

    def __init__(self, clock: Clock = default_clock) -> None:
        self.clock = clock

    def describe(self) -> list[Metric]:
        return []  # no database access at registration

    def collect(self) -> Iterator[Metric]:
        available = GaugeMetricFamily(
            "outbox_metrics_available", "1 when the outbox gauges could be read, 0 when the database query failed."
        )
        try:
            row = OutboxEvent.objects.filter(status=OutboxEvent.Status.PENDING).aggregate(
                pending=Count("id"), oldest=Min("created_at")
            )
        except DatabaseError:
            available.add_metric([], 0)
            yield available
            return
        available.add_metric([], 1)
        yield available
        yield GaugeMetricFamily("outbox_events_pending", "Outbox events not yet published.", value=row["pending"])
        oldest = row["oldest"]
        age = (self.clock.now() - oldest).total_seconds() if oldest is not None else 0.0
        yield GaugeMetricFamily(
            "outbox_oldest_pending_age_seconds", "Age of the oldest PENDING outbox event (0 when none).", value=age
        )


class BuildInfoCollector(Collector):
    """Constant `build_info{...} 1` naming the running build (NFR-094); values from the settings object."""

    def describe(self) -> list[Metric]:
        return []

    def collect(self) -> Iterator[Metric]:
        identity = build_identity(
            "ticketing-service",
            git_sha=env.git_sha,
            build_run_id=env.build_run_id,
            build_time=env.build_time,
            image_ref=env.image_ref,
        )
        gauge = GaugeMetricFamily(
            "build_info",
            "Build of the running service: source revision, CI run, build time and image (always 1).",
            labels=["service", "revision", "run_id", "built_at", "image"],
        )
        gauge.add_metric(
            [identity["service"], identity["revision"], identity["runId"], identity["builtAt"], identity["image"]], 1
        )
        yield gauge


SERVICE_REGISTRY = CollectorRegistry(auto_describe=False)
SERVICE_REGISTRY.register(BuildInfoCollector())
SERVICE_REGISTRY.register(OutboxCollector())


def metrics(request: HttpRequest) -> HttpResponse:
    """GET /metrics in the Prometheus text format."""
    if settings.PROMETHEUS_MULTIPROC_DIR:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=str(settings.PROMETHEUS_MULTIPROC_DIR))
    else:
        registry = REGISTRY
    return HttpResponse(generate_latest(registry) + generate_latest(SERVICE_REGISTRY), content_type=CONTENT_TYPE_LATEST)
