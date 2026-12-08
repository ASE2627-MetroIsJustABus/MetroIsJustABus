"""NFR-071: health endpoints and Prometheus metrics (.ai/sdd/specs/health-metrics/design.md)."""

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import LazySettings
from django.db import OperationalError, connection
from django.test import Client
from django.utils import timezone
from prometheus_client.parser import text_string_to_metric_families

from outbox.models import OutboxEvent

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-071")]

HTTP_FAMILIES = (
    "django_http_requests_total_by_view_transport_method_total",  # request rate by view and method
    "django_http_responses_total_by_status_view_method_total",  # errors: 4xx/5xx by status
    "django_http_requests_latency_seconds_by_view_method_bucket",  # latency histogram
)


def _gauges(text: str) -> dict[str, float]:
    return {
        sample.name: sample.value
        for family in text_string_to_metric_families(text)
        for sample in family.samples
        if family.type == "gauge" and not sample.labels
    }


def _outbox_row(status: str = "PENDING", age_seconds: int = 0) -> OutboxEvent:
    event_id = uuid.uuid4()
    row = OutboxEvent.objects.create(
        event_id=event_id,
        event_type="TestEvent",
        routing_key="test.event.happened",
        body={"eventId": str(event_id)},
        status=status,
    )
    if age_seconds:
        OutboxEvent.objects.filter(id=row.id).update(created_at=timezone.now() - timedelta(seconds=age_seconds))
    return row


def test_metrics_expose_request_status_and_latency_after_a_request() -> None:
    client = Client()
    client.get("/health/live")
    client.get("/does-not-exist")  # a 404 for the error counters

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/plain")
    text = response.content.decode()
    for family in HTTP_FAMILIES:
        assert family in text
    assert 'status="404"' in text


def test_outbox_gauges_count_pending_rows_and_the_oldest_age() -> None:
    _outbox_row(age_seconds=90)
    _outbox_row()
    _outbox_row(status="PUBLISHED", age_seconds=500)  # published rows are not queue depth

    gauges = _gauges(Client().get("/metrics").content.decode())

    assert gauges["outbox_metrics_available"] == 1
    assert gauges["outbox_events_pending"] == 2
    assert 90 <= gauges["outbox_oldest_pending_age_seconds"] < 300


def test_outbox_gauges_are_zero_without_pending_rows() -> None:
    gauges = _gauges(Client().get("/metrics").content.decode())
    assert (gauges["outbox_events_pending"], gauges["outbox_oldest_pending_age_seconds"]) == (0, 0)


def test_database_down_ready_is_503_with_dependency_and_metrics_still_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> None:
        raise OperationalError("connection refused (injected)")

    monkeypatch.setattr(connection, "ensure_connection", unavailable)
    client = Client()

    ready = client.get("/health/ready")
    live = client.get("/health/live")
    metrics = client.get("/metrics")

    assert (ready.status_code, ready.json()) == (503, {"status": "unavailable", "dependency": "database"})
    assert live.status_code == 200
    assert metrics.status_code == 200
    gauges = _gauges(metrics.content.decode())
    assert gauges["outbox_metrics_available"] == 0
    assert "outbox_events_pending" not in gauges


def test_multiprocess_mode_aggregates_worker_files_and_keeps_the_service_gauges(
    settings: LazySettings, tmp_path: Path
) -> None:
    settings.PROMETHEUS_MULTIPROC_DIR = tmp_path
    _outbox_row()

    response = Client().get("/metrics")

    assert response.status_code == 200
    assert _gauges(response.content.decode())["outbox_events_pending"] == 1
