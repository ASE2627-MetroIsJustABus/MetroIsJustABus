"""NFR-071: payment-sim health endpoints and Prometheus metrics (.ai/sdd/specs/health-metrics/design.md)."""

import pytest
from django.db import OperationalError, connection
from django.test import Client

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("NFR-071")]


def test_metrics_expose_request_status_and_latency_after_a_request() -> None:
    client = Client()
    client.get("/health/live")
    client.get("/does-not-exist")

    response = client.get("/metrics")

    assert response.status_code == 200
    text = response.content.decode()
    for family in (
        "django_http_requests_total_by_view_transport_method_total",
        "django_http_responses_total_by_status_view_method_total",
        "django_http_requests_latency_seconds_by_view_method_bucket",
    ):
        assert family in text
    assert 'status="404"' in text


def test_ready_checks_the_database_and_metrics_still_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    client = Client()
    assert client.get("/health/ready").json() == {"status": "ok"}

    def unavailable() -> None:
        raise OperationalError("database is locked (injected)")

    monkeypatch.setattr(connection, "ensure_connection", unavailable)

    ready = client.get("/health/ready")
    assert (ready.status_code, ready.json()) == (503, {"status": "unavailable", "dependency": "database"})
    assert client.get("/health/live").status_code == 200
    assert client.get("/metrics").status_code == 200
