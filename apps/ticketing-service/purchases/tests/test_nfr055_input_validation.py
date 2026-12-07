"""NFR-055: server-side validation of malformed and unauthorised input on ticketing-service write endpoints.

Every rejection must use the single error shape (conventions.md, API) and expose no internals (NFR-063).
"""

import uuid
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from django.conf import LazySettings
from django.test import Client
from rest_framework.test import APIClient

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket, ValidationAttempt

PURCHASES = "/api/ticketing/v1/purchases"
TICKETS = "/api/ticketing/v1/tickets"
VALIDATIONS = "/api/ticketing/v1/validations"
STAFF_TICKET_TYPES = "/api/ticketing/v1/staff/ticket-types"

SQL_PAYLOAD = "Robert'); DROP TABLE tickets;--"
SCRIPT_PAYLOAD = '<script>alert("x")</script>'
INTERNAL_MARKERS = ("Traceback", 'File "', "django.", "psycopg", "sqlite", "IntegrityError", "SELECT ")
VALIDATOR_TOKEN = "nfr055-validator-token"

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("NFR-055")]


def assert_error(response: Any, status: int, code: str) -> None:
    """Standard error shape, the expected code, and no stack trace or internals in the body."""
    assert response.status_code == status, response.content
    assert response["Content-Type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "correlationId"}
    assert body["error"]["code"] == code
    text = response.content.decode("utf-8")
    for marker in INTERNAL_MARKERS:
        assert marker not in text


def _purchase(client: APIClient, body: dict[str, Any], key: str | None = None) -> Any:
    headers = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid.uuid4())}
    return client.post(PURCHASES, body, format="json", **headers)


def _valid_purchase_body(ticket_type: TicketType) -> dict[str, Any]:
    return {"ticketTypeId": str(ticket_type.id), "expectedPriceCents": 150, "paymentMethodToken": "sim_approve"}


# --- purchases: authentication, role, ownership ---


def test_purchase_requires_a_token(ticket_type: TicketType, payment: Mock) -> None:
    assert_error(_purchase(APIClient(), _valid_purchase_body(ticket_type)), 401, "NOT_AUTHENTICATED")
    assert not Purchase.objects.exists()
    payment.pay.assert_not_called()


def test_purchase_rejects_a_forged_token(ticket_type: TicketType, payment: Mock) -> None:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer eyJhbGciOiJub25lIn0.eyJyb2xlIjoicGFzc2VuZ2VyIn0.")  # gitleaks:allow
    assert_error(_purchase(client, _valid_purchase_body(ticket_type)), 401, "NOT_AUTHENTICATED")
    payment.pay.assert_not_called()


def test_purchase_rejects_the_staff_role(
    api_client_for: Callable[[uuid.UUID, str], APIClient], ticket_type: TicketType, payment: Mock
) -> None:
    staff = api_client_for(uuid.uuid4(), "staff")
    assert_error(_purchase(staff, _valid_purchase_body(ticket_type)), 403, "PERMISSION_DENIED")
    payment.pay.assert_not_called()


def test_another_passengers_purchase_and_ticket_are_not_found(
    api_client_for: Callable[[uuid.UUID, str], APIClient], ticket_type: TicketType, payment: Mock
) -> None:
    owner = api_client_for(uuid.uuid4(), "passenger")
    intruder = api_client_for(uuid.uuid4(), "passenger")
    created = _purchase(owner, _valid_purchase_body(ticket_type))
    assert created.status_code == 201
    ticket_id = created.json()["ticketId"]

    assert_error(intruder.get(f"{PURCHASES}/{created.json()['id']}"), 404, "PURCHASE_NOT_FOUND")
    assert_error(intruder.get(f"{TICKETS}/{ticket_id}"), 404, "TICKET_NOT_FOUND")


# --- purchases: malformed bodies ---


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"ticketTypeId": None}, id="ticket-type-null"),
        pytest.param({"ticketTypeId": "not-a-uuid"}, id="ticket-type-not-uuid"),
        pytest.param({"ticketTypeId": SQL_PAYLOAD}, id="ticket-type-sql-payload"),
        pytest.param({"expectedPriceCents": "cheap"}, id="price-wrong-type"),
        pytest.param({"expectedPriceCents": -1}, id="price-negative"),
        pytest.param({"expectedPriceCents": [150]}, id="price-list"),
        pytest.param({"paymentMethodToken": "t" * 65}, id="token-over-long"),
        pytest.param({"paymentMethodToken": SCRIPT_PAYLOAD}, id="token-script-payload"),
        pytest.param({"paymentMethodToken": "sim' OR '1'='1"}, id="token-sql-payload"),
    ],
)
def test_purchase_rejects_malformed_bodies(
    passenger: APIClient, ticket_type: TicketType, payment: Mock, overrides: dict[str, Any]
) -> None:
    body = {**_valid_purchase_body(ticket_type), **overrides}
    assert_error(_purchase(passenger, body), 400, "VALIDATION_ERROR")
    assert not Purchase.objects.exists()
    payment.pay.assert_not_called()


@pytest.mark.parametrize("missing", ["ticketTypeId", "expectedPriceCents", "paymentMethodToken"])
def test_purchase_rejects_missing_fields(
    passenger: APIClient, ticket_type: TicketType, payment: Mock, missing: str
) -> None:
    body = _valid_purchase_body(ticket_type)
    del body[missing]
    assert_error(_purchase(passenger, body), 400, "VALIDATION_ERROR")
    payment.pay.assert_not_called()


@pytest.mark.parametrize("key", [None, "", "not-a-uuid", SQL_PAYLOAD], ids=["absent", "empty", "not-uuid", "sql"])
def test_purchase_rejects_a_missing_or_malformed_idempotency_key(
    passenger: APIClient, ticket_type: TicketType, payment: Mock, key: str | None
) -> None:
    headers = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": key}
    response = passenger.post(PURCHASES, _valid_purchase_body(ticket_type), format="json", **headers)
    assert_error(response, 400, "IDEMPOTENCY_KEY_REQUIRED")
    payment.pay.assert_not_called()


def test_purchase_rejects_unparseable_json(passenger: APIClient, payment: Mock) -> None:
    response = passenger.post(
        PURCHASES, data='{"ticketTypeId": ', content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
    )
    assert_error(response, 400, "MALFORMED_REQUEST")
    payment.pay.assert_not_called()


def test_purchase_never_applies_client_supplied_owner_price_or_status(
    api_client_for: Callable[[uuid.UUID, str], APIClient], ticket_type: TicketType, payment: Mock
) -> None:
    passenger_id = uuid.uuid4()
    other_passenger = uuid.uuid4()
    body = {
        **_valid_purchase_body(ticket_type),
        "passengerId": str(other_passenger),
        "priceCents": 1,
        "status": "COMPLETED",
        "id": str(uuid.uuid4()),
    }

    response = _purchase(api_client_for(passenger_id, "passenger"), body)

    assert response.status_code == 201
    purchase = Purchase.objects.get()
    assert purchase.passenger_id == passenger_id
    assert purchase.price_cents == ticket_type.price_cents
    assert str(purchase.id) != body["id"]
    assert Ticket.objects.get().passenger_id == passenger_id


# --- validations: device authentication and malformed bodies ---


@pytest.fixture
def validator_device(settings: LazySettings) -> APIClient:
    settings.VALIDATOR_TOKEN = VALIDATOR_TOKEN
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {VALIDATOR_TOKEN}")
    return client


def _validation_body() -> dict[str, Any]:
    return {"ticketId": str(uuid.uuid4()), "validatorId": str(uuid.uuid4()), "usedAt": "2026-12-07T10:00:00Z"}


def test_validation_requires_a_device_token(settings: LazySettings) -> None:
    settings.VALIDATOR_TOKEN = VALIDATOR_TOKEN
    response = APIClient().post(VALIDATIONS, _validation_body(), format="json")
    assert_error(response, 401, "NOT_AUTHENTICATED")


def test_validation_rejects_a_wrong_device_token(settings: LazySettings) -> None:
    settings.VALIDATOR_TOKEN = VALIDATOR_TOKEN
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer wrong-token")
    assert_error(client.post(VALIDATIONS, _validation_body(), format="json"), 401, "NOT_AUTHENTICATED")


def test_validation_rejects_a_passenger_token(settings: LazySettings, passenger: APIClient) -> None:
    settings.VALIDATOR_TOKEN = VALIDATOR_TOKEN
    response = passenger.post(VALIDATIONS, _validation_body(), format="json")
    assert_error(response, 401, "NOT_AUTHENTICATED")
    assert not ValidationAttempt.objects.exists()


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"ticketId": "not-a-uuid"}, id="ticket-not-uuid"),
        pytest.param({"ticketId": SQL_PAYLOAD}, id="ticket-sql-payload"),
        pytest.param({"validatorId": [42]}, id="validator-wrong-type"),
        pytest.param({"usedAt": "yesterday"}, id="used-at-malformed"),
        pytest.param({"usedAt": None}, id="used-at-null"),
    ],
)
def test_validation_rejects_malformed_bodies(validator_device: APIClient, overrides: dict[str, Any]) -> None:
    body = {**_validation_body(), **overrides}
    response = validator_device.post(VALIDATIONS, body, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))
    assert_error(response, 400, "VALIDATION_ERROR")
    assert not ValidationAttempt.objects.exists()


# --- staff ticket types ---


def _ticket_type_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"code": "NFR", "name": "NFR type", "description": "Test.", "priceCents": 100}
    body.update(overrides)
    return body


def test_staff_ticket_type_create_requires_staff(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> None:
    assert_error(APIClient().post(STAFF_TICKET_TYPES, _ticket_type_body(), format="json"), 401, "NOT_AUTHENTICATED")
    passenger = api_client_for(uuid.uuid4(), "passenger")
    assert_error(passenger.post(STAFF_TICKET_TYPES, _ticket_type_body(), format="json"), 403, "PERMISSION_DENIED")
    assert not TicketType.objects.filter(code="NFR").exists()


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"code": None}, id="code-null"),
        pytest.param({"code": "C" * 51}, id="code-over-long"),
        pytest.param({"name": "n" * 201}, id="name-over-long"),
        pytest.param({"priceCents": "free"}, id="price-wrong-type"),
        pytest.param({"priceCents": -5}, id="price-negative"),
        pytest.param({"currency": "euro"}, id="currency-malformed"),
        pytest.param({"currency": "EU'; --"}, id="currency-sql-payload"),
    ],
)
def test_staff_ticket_type_create_rejects_malformed_bodies(
    api_client_for: Callable[[uuid.UUID, str], APIClient], overrides: dict[str, Any]
) -> None:
    staff = api_client_for(uuid.uuid4(), "staff")
    assert_error(staff.post(STAFF_TICKET_TYPES, _ticket_type_body(**overrides), format="json"), 400, "VALIDATION_ERROR")


def test_staff_ticket_type_stores_script_text_as_data_and_ignores_extra_fields(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
) -> None:
    staff = api_client_for(uuid.uuid4(), "staff")
    forced_id = str(uuid.uuid4())

    response = staff.post(
        STAFF_TICKET_TYPES,
        _ticket_type_body(name=SCRIPT_PAYLOAD, description=SQL_PAYLOAD, id=forced_id, status="RETIRED"),
        format="json",
    )

    assert response.status_code == 201
    assert response["Content-Type"].startswith("application/json")
    ticket_type = TicketType.objects.get(code="NFR")
    assert (ticket_type.name, ticket_type.description) == (SCRIPT_PAYLOAD, SQL_PAYLOAD)
    assert str(ticket_type.id) != forced_id
    assert ticket_type.status == TicketType.Status.ACTIVE


def test_unparseable_json_from_an_anonymous_caller_is_rejected_before_parsing() -> None:
    response = Client().post(STAFF_TICKET_TYPES, data="{", content_type="application/json")
    assert_error(response, 401, "NOT_AUTHENTICATED")


def test_unparseable_json_from_staff_is_a_malformed_request(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
) -> None:
    staff = api_client_for(uuid.uuid4(), "staff")
    response = staff.post(STAFF_TICKET_TYPES, data="{", content_type="application/json")
    assert_error(response, 400, "MALFORMED_REQUEST")
