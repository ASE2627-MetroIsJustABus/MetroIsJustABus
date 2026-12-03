"""Tests for ticketing-service correlation ID middleware, outbound propagation, and log redaction (NFR-070)."""

import uuid

import httpx
import pytest
import structlog
from django.http import HttpResponse
from django.test import RequestFactory
from metro_common.correlation import HEADER, get_correlation_id, reset_correlation_id, set_correlation_id
from structlog.testing import capture_logs

from common.correlation import CorrelationIdMiddleware
from common.http import ServiceHttpClient
from common.logging import redact_secrets


def _ok_view(_request: object) -> HttpResponse:
    """Return a minimal HTTP 200 response for middleware unit tests."""
    return HttpResponse(b"ok")


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_correlation_id_is_created_when_missing() -> None:
    """Generate a UUIDv4 X-Correlation-Id when the incoming request omits one."""
    request = RequestFactory().get("/health/live")

    middleware = CorrelationIdMiddleware(_ok_view)
    response = middleware(request)

    assert HEADER in response
    uuid.UUID(response[HEADER])


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_valid_incoming_correlation_id_is_preserved() -> None:
    """Preserve a valid incoming X-Correlation-Id across the response."""
    custom_cid = "ticketing-corr-id-12345"
    request = RequestFactory().get("/health/live", HTTP_X_CORRELATION_ID=custom_cid)

    middleware = CorrelationIdMiddleware(_ok_view)
    response = middleware(request)

    assert response[HEADER] == custom_cid


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_malformed_correlation_id_is_replaced() -> None:
    """Replace an unsafe or malformed incoming X-Correlation-Id with a fresh UUIDv4."""
    malformed_cid = "invalid correlation id &!@#"
    request = RequestFactory().get("/health/live", HTTP_X_CORRELATION_ID=malformed_cid)

    middleware = CorrelationIdMiddleware(_ok_view)
    response = middleware(request)

    assert response[HEADER] != malformed_cid
    uuid.UUID(response[HEADER])


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_middleware_binds_correlation_id_and_redacts_secrets_in_structured_logs() -> None:
    """Bind correlation_id into structured logs during a request and redact secret fields."""
    custom_cid = "sync-trace-corr-001"
    request = RequestFactory().get("/api/ticketing/v1/purchases", HTTP_X_CORRELATION_ID=custom_cid)
    logger = structlog.get_logger("ticketing.test")

    def _logging_view(_req: object) -> HttpResponse:
        logger.info(
            "ticketing_request_handled",
            correlation_id=get_correlation_id(),
            password="pass-secret-value",
            token="tok-secret-value",
            payment_method_token="pm-secret-value",
        )
        return HttpResponse(b"ok")

    middleware = CorrelationIdMiddleware(_logging_view)
    with capture_logs(processors=[redact_secrets]) as logs:
        response = middleware(request)

    assert response[HEADER] == custom_cid
    assert len(logs) == 1
    entry = logs[0]
    assert entry["event"] == "ticketing_request_handled"
    assert entry["correlation_id"] == custom_cid
    assert entry["password"] == "[redacted]"
    assert entry["token"] == "[redacted]"
    assert entry["payment_method_token"] == "[redacted]"


@pytest.mark.unit
@pytest.mark.req("NFR-070")
def test_service_http_client_propagates_correlation_id_on_sync_calls() -> None:
    """Forward the active correlation_id via X-Correlation-Id on outbound synchronous HTTP calls."""
    captured_headers: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return httpx.Response(200, json={"status": "ok"})

    client = ServiceHttpClient(
        base_url="http://core-backend.test",
        service_token="svc-token-placeholder",
        transport=httpx.MockTransport(_handler),
    )
    token = set_correlation_id("sync-cross-service-42")
    try:
        response = client.post_json("/internal/check", json={"item": "ticket"})
    finally:
        reset_correlation_id(token)

    assert response.status_code == 200
    assert captured_headers.get("x-correlation-id") == "sync-cross-service-42"
