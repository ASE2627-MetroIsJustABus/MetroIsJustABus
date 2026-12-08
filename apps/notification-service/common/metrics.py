"""Prometheus /metrics for notification-service (NFR-071, .ai/sdd/specs/health-metrics/design.md).

HTTP request, status and latency metrics come from django-prometheus middleware. gunicorn runs 2 workers, so in
containers PROMETHEUS_MULTIPROC_DIR is set and the worker files are aggregated per scrape (prometheus_client
multiprocess mode); without it (tests, manage.py) the in-process registry is used. Service gauges below are computed
at scrape time from one cheap query and report `*_metrics_available 0` instead of failing when the database is down.
/metrics is not routed by the web app's nginx (it proxies /api/* only).
"""

from collections.abc import Iterator

from django.conf import settings
from django.db import DatabaseError
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest, multiprocess
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from notifications.models import DeliveryStatus, NotificationRecord


class NotificationRecordCollector(Collector):
    """Notification records waiting for delivery (PENDING) or failed (FAILED), by channel."""

    def describe(self) -> list[Metric]:
        return []  # no database access at registration

    def collect(self) -> Iterator[Metric]:
        available = GaugeMetricFamily(
            "notification_metrics_available", "1 when the notification gauges could be read, 0 when the query failed."
        )
        try:
            rows = list(
                NotificationRecord.objects.filter(status__in=[DeliveryStatus.PENDING, DeliveryStatus.FAILED])
                .values("status", "channel")
                .annotate(n=Count("id"))
            )
        except DatabaseError:
            available.add_metric([], 0)
            yield available
            return
        available.add_metric([], 1)
        yield available
        records = GaugeMetricFamily(
            "notification_records", "Notification records waiting or failed.", labels=["status", "channel"]
        )
        for status in (DeliveryStatus.PENDING, DeliveryStatus.FAILED):
            for row in rows:
                if row["status"] == status:
                    records.add_metric([status, row["channel"]], row["n"])
            if not any(row["status"] == status for row in rows):
                records.add_metric([status, "all"], 0)
        yield records


SERVICE_REGISTRY = CollectorRegistry(auto_describe=False)
SERVICE_REGISTRY.register(NotificationRecordCollector())


def metrics(request: HttpRequest) -> HttpResponse:
    """GET /metrics in the Prometheus text format."""
    if settings.PROMETHEUS_MULTIPROC_DIR:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=str(settings.PROMETHEUS_MULTIPROC_DIR))
    else:
        registry = REGISTRY
    return HttpResponse(generate_latest(registry) + generate_latest(SERVICE_REGISTRY), content_type=CONTENT_TYPE_LATEST)
