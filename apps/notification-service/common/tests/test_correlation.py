import uuid

import pytest
from django.http import HttpResponse
from django.test import RequestFactory
from metro_common.correlation import HEADER
from structlog.testing import capture_logs

from common.correlation import CorrelationIdMiddleware
from inbox.services import record_inbox_event


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_correlation_id_is_created_when_missing() -> None:
    factory = RequestFactory()
    request = factory.get("/health/live")

    def get_response(req: object) -> HttpResponse:
        return HttpResponse(b"ok")

    middleware = CorrelationIdMiddleware(get_response)
    response = middleware(request)

    assert HEADER in response
    # Should be a valid UUIDv4
    uuid.UUID(response[HEADER])


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_valid_incoming_correlation_id_is_preserved() -> None:
    factory = RequestFactory()
    custom_cid = "test-corr-id-12345"
    request = factory.get("/health/live", HTTP_X_CORRELATION_ID=custom_cid)

    def get_response(req: object) -> HttpResponse:
        return HttpResponse(b"ok")

    middleware = CorrelationIdMiddleware(get_response)
    response = middleware(request)

    assert response[HEADER] == custom_cid


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_malformed_correlation_id_is_replaced() -> None:
    factory = RequestFactory()
    malformed_cid = "invalid correlation id with spaces &!@#"
    request = factory.get("/health/live", HTTP_X_CORRELATION_ID=malformed_cid)

    def get_response(req: object) -> HttpResponse:
        return HttpResponse(b"ok")

    middleware = CorrelationIdMiddleware(get_response)
    response = middleware(request)

    assert response[HEADER] != malformed_cid
    uuid.UUID(response[HEADER])


@pytest.mark.django_db
@pytest.mark.req("NFR-070")
def test_async_inbox_event_logs_propagated_correlation_id_without_secrets() -> None:
    """Verify async event ingestion logs the upstream correlation_id without secret fields."""
    async_cid = "async-event-trace-99"
    event_id = uuid.uuid4()

    with capture_logs() as logs:
        inbox_event, created = record_inbox_event(
            event_id=event_id,
            event_type="ticketing.ticket.purchased",
            producer="ticketing-service",
            correlation_id=async_cid,
            payload={"ticketId": str(uuid.uuid4()), "passengerId": str(uuid.uuid4())},
        )

    assert created is True
    assert inbox_event.correlation_id == async_cid
    recorded = [entry for entry in logs if entry.get("event") == "inbox_event_recorded"]
    assert len(recorded) == 1
    assert recorded[0]["correlation_id"] == async_cid
    assert recorded[0]["producer"] == "ticketing-service"
    assert "password" not in recorded[0]
    assert "token" not in recorded[0]
