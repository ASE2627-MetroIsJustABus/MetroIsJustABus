"""NFR-071: health endpoints and Prometheus metrics (.ai/sdd/specs/health-metrics/design.md)."""

import uuid

import pytest
from django.db import OperationalError, connection
from django.test import Client
from prometheus_client.parser import text_string_to_metric_families

from notifications.models import DeliveryStatus, NotificationRecord

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-071")]

HTTP_FAMILIES = (
    "django_http_requests_total_by_view_transport_method_total",
    "django_http_responses_total_by_status_view_method_total",
    "django_http_requests_latency_seconds_by_view_method_bucket",
)


def _samples(text: str, name: str) -> dict[tuple[tuple[str, str], ...], float]:
    return {
        tuple(sorted(sample.labels.items())): sample.value
        for family in text_string_to_metric_families(text)
        for sample in family.samples
        if sample.name == name
    }


def _record(status: str, channel: str = "IN_APP") -> None:
    NotificationRecord.objects.create(event_id=uuid.uuid4(), passenger_id=uuid.uuid4(), channel=channel, status=status)


def test_metrics_expose_request_status_and_latency_after_a_request() -> None:
    client = Client()
    client.get("/health/live")
    client.get("/does-not-exist")

    response = client.get("/metrics")

    assert response.status_code == 200
    text = response.content.decode()
    for family in HTTP_FAMILIES:
        assert family in text
    assert 'status="404"' in text


def test_notification_gauge_counts_waiting_and_failed_records_by_channel() -> None:
    _record(DeliveryStatus.PENDING, "EMAIL")
    _record(DeliveryStatus.PENDING, "EMAIL")
    _record(DeliveryStatus.FAILED, "IN_APP")
    _record(DeliveryStatus.DELIVERED, "IN_APP")  # delivered records are not waiting

    text = Client().get("/metrics").content.decode()

    assert _samples(text, "notification_metrics_available") == {(): 1}
    assert _samples(text, "notification_records") == {
        (("channel", "EMAIL"), ("status", "PENDING")): 2,
        (("channel", "IN_APP"), ("status", "FAILED")): 1,
    }


def test_notification_gauge_reports_zero_when_nothing_waits() -> None:
    text = Client().get("/metrics").content.decode()
    assert _samples(text, "notification_records") == {
        (("channel", "all"), ("status", "PENDING")): 0,
        (("channel", "all"), ("status", "FAILED")): 0,
    }


def test_database_down_ready_is_503_with_dependency_and_metrics_still_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> None:
        raise OperationalError("connection refused (injected)")

    monkeypatch.setattr(connection, "ensure_connection", unavailable)
    client = Client()

    ready = client.get("/health/ready")

    assert (ready.status_code, ready.json()) == (503, {"status": "unavailable", "dependency": "database"})
    assert client.get("/health/live").status_code == 200
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert _samples(metrics.content.decode(), "notification_metrics_available") == {(): 0}
