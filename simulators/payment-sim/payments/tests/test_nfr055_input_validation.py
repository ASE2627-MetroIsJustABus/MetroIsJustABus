"""NFR-055: payment-sim rejects malformed and unauthorised input with its contracted error shape.

payment-sim's versioned contract (contracts/openapi/payment-sim.v1.json) defines `{"error": {"code"}}` for
domain errors and DRF's `{"detail"}` for framework errors such as 401. These tests assert that contract and
that no internals leak; aligning it with the platform error shape is a separate contract change.
"""

import uuid
from typing import Any

import pytest
from django.conf import LazySettings
from django.test import Client
from rest_framework.test import APIClient

from payments.models import Payment

PAYMENTS = "/api/payment-sim/v1/payments"
SQL_PAYLOAD = "sim' OR '1'='1"
INTERNAL_MARKERS = ("Traceback", 'File "', "django.", "sqlite", "IntegrityError", "SELECT ")

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("NFR-055")]


def assert_no_internals(response: Any) -> None:
    assert response["Content-Type"].startswith("application/json")
    text = response.content.decode("utf-8")
    for marker in INTERNAL_MARKERS:
        assert marker not in text


def assert_domain_error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.content
    assert response.json() == {"error": {"code": code}}
    assert_no_internals(response)


def assert_framework_error(response: Any, status: int) -> None:
    assert response.status_code == status, response.content
    assert set(response.json()) == {"detail"}
    assert_no_internals(response)


@pytest.fixture
def service_client(settings: LazySettings) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {settings.SERVICE_TOKEN}")
    return client


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"amountCents": 150, "currency": "EUR", "paymentMethodToken": "sim_approve"}
    body.update(overrides)
    return body


def _post(client: APIClient, body: dict[str, Any], key: str | None = None) -> Any:
    return client.post(PAYMENTS, body, format="json", HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()))


def test_payment_requires_the_service_token() -> None:
    assert_framework_error(_post(APIClient(), _body()), 401)
    assert not Payment.objects.exists()


@pytest.mark.parametrize(
    "header",
    ["Bearer wrong-token", "Bearer ", "Basic c2VydmljZTp0b2tlbg==", "Bearer eyJhbGciOiJub25lIn0.e30."],
    ids=["wrong-token", "empty-token", "basic-scheme", "unsigned-jwt"],
)
def test_payment_rejects_wrong_credentials(header: str) -> None:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=header)
    assert_framework_error(_post(client, _body()), 401)
    assert not Payment.objects.exists()


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"amountCents": "lots"}, id="amount-wrong-type"),
        pytest.param({"amountCents": -1}, id="amount-negative"),
        pytest.param({"amountCents": None}, id="amount-null"),
        pytest.param({"currency": "euro"}, id="currency-malformed"),
        pytest.param({"currency": "EU'; --"}, id="currency-sql-payload"),
        pytest.param({"paymentMethodToken": "t" * 65}, id="token-over-long"),
        pytest.param({"paymentMethodToken": ["sim_approve"]}, id="token-list"),
    ],
)
def test_payment_rejects_malformed_bodies(service_client: APIClient, overrides: dict[str, Any]) -> None:
    assert_domain_error(_post(service_client, _body(**overrides)), 400, "VALIDATION_ERROR")
    assert not Payment.objects.exists()


@pytest.mark.parametrize("missing", ["amountCents", "currency", "paymentMethodToken"])
def test_payment_rejects_missing_fields(service_client: APIClient, missing: str) -> None:
    body = _body()
    del body[missing]
    assert_domain_error(_post(service_client, body), 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("key", ["", "not-a-uuid", SQL_PAYLOAD], ids=["empty", "not-uuid", "sql"])
def test_payment_rejects_a_malformed_idempotency_key(service_client: APIClient, key: str) -> None:
    response = service_client.post(PAYMENTS, _body(), format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert_domain_error(response, 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert not Payment.objects.exists()


def test_sql_text_in_the_token_is_an_ordinary_decline(service_client: APIClient) -> None:
    response = _post(service_client, _body(paymentMethodToken=SQL_PAYLOAD))

    assert response.status_code == 200
    assert_no_internals(response)
    payment = Payment.objects.get()
    assert payment.charge_count == 0


def test_unparseable_json_is_rejected_without_internals(settings: LazySettings) -> None:
    response = Client().post(
        PAYMENTS,
        data='{"amountCents": ',
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {settings.SERVICE_TOKEN}",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 400
    assert_no_internals(response)
