"""NFR-063: errors are reported in plain language without technical internals; details stay in the logs.

Design: .ai/sdd/specs/understandable-errors/tasks.md. Every case checks the standard shape
{"error": {"code", "message", "correlationId"}}, that the body carries no exception text, SQL, traceback or
setting values, and (for failures) that the details are logged with the request's correlation_id.
"""

import json
from typing import Any

import pytest
from django.conf import settings
from django.db import DatabaseError, OperationalError, connection
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import path

import config.urls as base_urls

SECRET_TEXT = "password=hunter2-nfr063"
SQL_TEXT = 'relation "nfr063_table" does not exist: SELECT password_hash FROM users'
INTERNALS = (
    "Traceback",
    'File "',
    "django.",
    "psycopg",
    "sqlite",
    "SELECT",
    "hunter2",
    "RuntimeError",
    "DatabaseError",
)


def _boom(request: HttpRequest) -> HttpResponse:
    raise RuntimeError(f"unexpected failure outside DRF with {SECRET_TEXT}")


# Test-only URLconf: the service's own routes, its error handlers, plus one plain Django view that fails.
urlpatterns = [path("api/nfr063-boom", _boom), *base_urls.urlpatterns]
handler400 = base_urls.handler400
handler403 = base_urls.handler403
handler404 = base_urls.handler404
handler500 = base_urls.handler500

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-063"), pytest.mark.urls(__name__)]


def assert_plain_error(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.content
    assert response["Content-Type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "correlationId"}
    assert body["error"]["code"] == code
    assert body["error"]["correlationId"] == response["X-Correlation-Id"]
    text = response.content.decode()
    for marker in (*INTERNALS, str(settings.SECRET_KEY)):
        assert marker not in text
    return body


def logged_failure(output: str, correlation_id: str) -> dict[str, Any]:
    """The structured log line for the failure, carrying the correlation id and the diagnostic details."""
    for line in output.splitlines():
        if line.startswith("{") and '"unexpected_failure"' in line:
            record = json.loads(line)
            if record.get("correlation_id") == correlation_id:
                return record
    raise AssertionError(f"no unexpected_failure log line with correlation_id {correlation_id}")


def test_unknown_api_path_is_a_json_404() -> None:
    assert_plain_error(Client().get(API_PREFIX + "no-such-resource"), 404, "NOT_FOUND")
    assert_plain_error(Client().get("/no-such-page"), 404, "NOT_FOUND")


def test_exception_outside_drf_is_a_json_500_and_logged_with_correlation_id(capsys: pytest.CaptureFixture[str]) -> None:
    response = Client(raise_request_exception=False).get("/api/nfr063-boom", HTTP_X_CORRELATION_ID="nfr063-outside")

    assert_plain_error(response, 500, "INTERNAL_ERROR")
    record = logged_failure(capsys.readouterr().out, "nfr063-outside")
    assert "RuntimeError" in record["exception"]
    assert record["path"] == "/api/nfr063-boom"


@pytest.mark.parametrize(
    "error",
    [RuntimeError(f"bug with {SECRET_TEXT}"), DatabaseError(SQL_TEXT)],
    ids=["unhandled-exception", "database-error"],
)
def test_failure_inside_a_drf_view_is_a_json_500_and_logged(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    response = failing_drf_request(monkeypatch, fail)

    assert_plain_error(response, 500, "INTERNAL_ERROR")
    record = logged_failure(capsys.readouterr().out, response["X-Correlation-Id"])
    assert type(error).__name__ in record["exception"]


def test_database_unavailable_is_reported_as_the_dependency_not_the_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> None:
        raise OperationalError(f"could not connect to server: {SQL_TEXT}")

    monkeypatch.setattr(connection, "ensure_connection", unavailable)

    response = Client().get("/health/ready")

    assert (response.status_code, response.json()) == (503, {"status": "unavailable", "dependency": "database"})
    assert "could not connect" not in response.content.decode()


# --- ticketing-service specific ---

import uuid  # noqa: E402

import httpx  # noqa: E402

from common.http import ServiceHttpClient  # noqa: E402
from purchases.clients import HttpPaymentClient  # noqa: E402
from ticket_types.models import TicketType  # noqa: E402

API_PREFIX = "/api/ticketing/v1/"


def failing_drf_request(monkeypatch: pytest.MonkeyPatch, fail: Any) -> Any:
    from ticket_types.api.views import TicketTypeListView

    monkeypatch.setattr(TicketTypeListView, "get", fail)
    return Client().get("/api/ticketing/v1/ticket-types")


def test_validation_error_is_plain_and_does_not_echo_the_input(passenger: Any) -> None:
    response = passenger.post(
        "/api/ticketing/v1/purchases",
        {"ticketTypeId": "not-a-uuid-nfr063", "expectedPriceCents": -1, "paymentMethodToken": "x"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    body = assert_plain_error(response, 400, "VALIDATION_ERROR")
    assert "not-a-uuid-nfr063" not in json.dumps(body)


def test_missing_token_is_401_and_wrong_role_is_403(api_client_for: Any) -> None:
    from rest_framework.test import APIClient

    assert_plain_error(APIClient().post("/api/ticketing/v1/purchases", {}, format="json"), 401, "NOT_AUTHENTICATED")
    staff = api_client_for(uuid.uuid4(), "staff")
    assert_plain_error(staff.post("/api/ticketing/v1/purchases", {}, format="json"), 403, "PERMISSION_DENIED")


def test_payment_timeout_keeps_its_documented_result(
    passenger: Any, ticket_type: TicketType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dependency failure already mapped by the purchase design: 202 PENDING + Retry-After (OQ-01), no internals."""

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out after 3 s talking to http://payment-sim:8000", request=request)

    client = HttpPaymentClient(
        ServiceHttpClient("http://payment-sim.test", "t", transport=httpx.MockTransport(timeout))
    )
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: client)

    response = passenger.post(
        "/api/ticketing/v1/purchases",
        {"ticketTypeId": str(ticket_type.id), "expectedPriceCents": 150, "paymentMethodToken": "sim_approve"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )

    assert response.status_code == 202
    assert response.json()["status"] == "PENDING"
    assert "Retry-After" in response
    for marker in ("payment-sim", "timed out", "ReadTimeout", "Traceback"):
        assert marker not in response.content.decode()
