"""Unit and integration tests for staff ticket-type management (FR-080)."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import LazySettings
from rest_framework.test import APIClient

from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from ticket_types import selectors, services
from ticket_types.exceptions import InvalidTicketTypeData, TicketTypeCodeConflict, TicketTypeNotFound
from ticket_types.models import TicketType
from ticket_types.services import TicketTypeCreate, TicketTypeUpdate
from tickets.models import Ticket, Validator

pytestmark = [pytest.mark.req("FR-080")]

CATALOGUE_URL = "/api/ticketing/v1/ticket-types"
PURCHASES_URL = "/api/ticketing/v1/purchases"
VALIDATIONS_URL = "/api/ticketing/v1/validations"


def _passenger_client(settings: LazySettings, passenger_id: uuid.UUID) -> APIClient:
    """Build an authenticated passenger APIClient for purchase and ticket checks."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    settings.JWT_PUBLIC_KEY = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    settings.JWT_ISSUER = "ticketing-test"
    token = jwt.encode(
        {
            "sub": str(passenger_id),
            "role": "passenger",
            "iss": "ticketing-test",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        key,
        algorithm="RS256",
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def _validator_client(settings: LazySettings) -> APIClient:
    """Build an authenticated validator APIClient for entrance validation checks."""
    settings.VALIDATOR_TOKEN = "test-validator-device-token"
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer test-validator-device-token")
    return client


def _mock_approved_payment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the purchase view payment client to approve payments."""
    payment = Mock(spec=PaymentClient)
    payment.pay.side_effect = lambda **_: PaymentResult(PaymentOutcome.APPROVED, payment_id=f"pay_{uuid.uuid4()}")
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: payment)


@pytest.mark.unit
def test_validation_helpers_accept_valid_inputs() -> None:
    """Verify code, name, price, currency, and terms validators accept valid configurations."""
    stop_id = str(uuid.uuid4())
    assert services.validate_ticket_type_code("  PASS_24H  ") == "PASS_24H"
    assert services.validate_ticket_type_name("  24h Pass  ") == "24h Pass"
    assert services.validate_price_cents(0) == 0
    assert services.validate_currency("EUR") == "EUR"
    assert services.validate_terms_config(
        {
            "journeys": 5,
            "period_minutes": 1440,
            "allowed_stop_ids": [stop_id],
            "expires_at": "2027-01-01T00:00:00Z",
        }
    ) == {
        "journeys": 5,
        "period_minutes": 1440,
        "allowed_stop_ids": [stop_id],
        "expires_at": "2027-01-01T00:00:00Z",
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    ("fn", "arg"),
    [
        (services.validate_ticket_type_code, "   "),
        (services.validate_ticket_type_code, "X" * 51),
        (services.validate_ticket_type_name, ""),
        (services.validate_price_cents, -1),
        (services.validate_price_cents, True),
        (services.validate_currency, "eur"),
        (services.validate_currency, "EURO"),
        (services.validate_terms_config, {"journeys": 0}),
        (services.validate_terms_config, {"period_minutes": -10}),
        (services.validate_terms_config, {"allowed_stop_ids": ["not-a-uuid"]}),
        (services.validate_terms_config, {"expires_at": "not-a-date"}),
    ],
)
def test_validation_helpers_reject_invalid_inputs(fn: object, arg: object) -> None:
    """Verify invalid ticket-type fields raise InvalidTicketTypeData."""
    with pytest.raises(InvalidTicketTypeData):
        fn(arg)  # type: ignore[operator]


@pytest.mark.integration
@pytest.mark.django_db
def test_staff_can_create_and_edit_ticket_type_and_catalogue_reflects_changes() -> None:
    """Verify staff can create and edit price, validity, conditions, and journey count (FR-080)."""
    stop_id = str(uuid.uuid4())
    created = services.create_ticket_type(
        TicketTypeCreate(
            code="COMMUTER_5",
            name="5-Journey Commuter",
            description="Five journeys within 90 minutes.",
            price_cents=650,
            currency="EUR",
            terms={"journeys": 5, "period_minutes": 90, "allowed_stop_ids": [stop_id]},
        )
    )
    assert created.status == TicketType.Status.ACTIVE

    catalogue = APIClient().get(CATALOGUE_URL)
    assert catalogue.status_code == 200
    assert [item["code"] for item in catalogue.json()["results"]] == ["COMMUTER_5"]

    updated = services.update_ticket_type(
        created.id,
        TicketTypeUpdate(
            name="10-Journey Commuter",
            description="Updated ten journeys.",
            price_cents=1100,
            terms={"journeys": 10, "period_minutes": 180},
        ),
    )
    assert updated.name == "10-Journey Commuter"
    assert updated.price_cents == 1100
    assert updated.terms == {"journeys": 10, "period_minutes": 180}


@pytest.mark.integration
@pytest.mark.django_db
def test_duplicate_code_and_unknown_id_raise_domain_errors() -> None:
    """Verify duplicate code raises TicketTypeCodeConflict and missing ID raises TicketTypeNotFound."""
    services.create_ticket_type(
        TicketTypeCreate(
            code="UNIQUE_CODE",
            name="Unique",
            description="Desc",
            price_cents=200,
            currency="EUR",
            terms={"journeys": 1},
        )
    )
    with pytest.raises(TicketTypeCodeConflict):
        services.create_ticket_type(
            TicketTypeCreate(
                code="UNIQUE_CODE",
                name="Duplicate",
                description="Desc",
                price_cents=300,
                currency="EUR",
                terms={"journeys": 2},
            )
        )

    missing_id = uuid.uuid4()
    with pytest.raises(TicketTypeNotFound):
        services.update_ticket_type(missing_id, TicketTypeUpdate(price_cents=500))
    with pytest.raises(TicketTypeNotFound):
        services.retire_ticket_type(missing_id)


@pytest.mark.integration
@pytest.mark.django_db
def test_retiring_ticket_type_removes_from_catalogue_and_blocks_purchase_while_preserving_issued_tickets(
    monkeypatch: pytest.MonkeyPatch,
    settings: LazySettings,
) -> None:
    """Retire a ticket type after purchase: catalogue hides it, new buys fail, issued ticket still validates."""
    _mock_approved_payment(monkeypatch)
    passenger_id = uuid.uuid4()
    passenger = _passenger_client(settings, passenger_id)
    validator_client = _validator_client(settings)
    validator = Validator.objects.create(
        stop_id=uuid.uuid4(),
        status=Validator.Status.ACTIVE,
        code=f"VAL-{uuid.uuid4().hex[:6]}",
    )

    ticket_type = services.create_ticket_type(
        TicketTypeCreate(
            code="SEASONAL_PASS",
            name="Seasonal 2-Journey",
            description="Two journeys before retirement.",
            price_cents=350,
            currency="EUR",
            terms={"journeys": 2},
        )
    )

    purchase_res = passenger.post(
        PURCHASES_URL,
        {
            "ticketTypeId": str(ticket_type.id),
            "expectedPriceCents": 350,
            "paymentMethodToken": "sim_approve",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID="corr-fr080-1",
    )
    assert purchase_res.status_code == 201
    ticket_id = purchase_res.json()["ticketId"]

    retired = services.retire_ticket_type(ticket_type.id)
    assert retired.status == TicketType.Status.RETIRED
    assert list(selectors.active_ticket_types()) == []
    assert [t.id for t in selectors.list_all_ticket_types(status=TicketType.Status.RETIRED)] == [ticket_type.id]

    catalogue_res = APIClient().get(CATALOGUE_URL)
    assert catalogue_res.status_code == 200
    assert catalogue_res.json()["results"] == []

    blocked_purchase = passenger.post(
        PURCHASES_URL,
        {
            "ticketTypeId": str(ticket_type.id),
            "expectedPriceCents": 350,
            "paymentMethodToken": "sim_approve",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID="corr-fr080-2",
    )
    assert blocked_purchase.status_code == 422
    assert blocked_purchase.json()["error"]["code"] == "TICKET_TYPE_NOT_AVAILABLE"

    # Already issued ticket retains its terms (FR-081) and validates normally.
    validation_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": ticket_id,
            "validatorId": str(validator.id),
            "usedAt": datetime(2026, 12, 5, 16, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert validation_res.status_code == 200
    assert validation_res.json()["result"] == "ACCEPTED"

    issued_ticket = Ticket.objects.get(id=ticket_id)
    assert issued_ticket.price_cents == 350
    assert issued_ticket.terms_snapshot == {"journeys": 2}
    assert issued_ticket.remaining_journeys == 1
