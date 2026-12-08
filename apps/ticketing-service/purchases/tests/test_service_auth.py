"""NFR-053 payment client configuration boundary on purchase creation."""

import uuid
from collections.abc import Iterator

import pytest
from django.conf import LazySettings
from rest_framework.test import APIClient

from purchases.clients import get_payment_client
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.req("NFR-053"), pytest.mark.django_db]
PURCHASES = "/api/ticketing/v1/purchases"
CORRELATION_ID = "ticketing-service-auth-correlation"


@pytest.fixture(autouse=True)
def _clear_payment_client_cache() -> Iterator[None]:
    get_payment_client.cache_clear()
    try:
        yield
    finally:
        get_payment_client.cache_clear()


@pytest.mark.parametrize("token", ["", " ", "bad token", "non-ascii-\u00e9"])
def test_purchase_returns_503_when_payment_token_missing_or_malformed(
    passenger: APIClient,
    ticket_type: TicketType,
    settings: LazySettings,
    caplog: pytest.LogCaptureFixture,
    token: str,
) -> None:
    settings.PAYMENT_SIM_TOKEN = token

    response = passenger.post(
        PURCHASES,
        {
            "ticketTypeId": str(ticket_type.id),
            "expectedPriceCents": ticket_type.price_cents,
            "paymentMethodToken": "sim_approve",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID=CORRELATION_ID,
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
    assert response.json()["error"]["correlationId"] == CORRELATION_ID
    assert "Traceback" not in response.content.decode()
    if token.strip():
        assert token not in response.content.decode()
        assert token not in caplog.text
    assert not Purchase.objects.exists()
    assert not Ticket.objects.exists()


@pytest.mark.parametrize("url", ["", "ftp://payment-sim.invalid"])
def test_purchase_returns_503_when_payment_url_invalid(
    passenger: APIClient,
    ticket_type: TicketType,
    settings: LazySettings,
    url: str,
) -> None:
    settings.PAYMENT_SIM_URL = url
    settings.PAYMENT_SIM_TOKEN = "configured"

    response = passenger.post(
        PURCHASES,
        {
            "ticketTypeId": str(ticket_type.id),
            "expectedPriceCents": ticket_type.price_cents,
            "paymentMethodToken": "sim_approve",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID=CORRELATION_ID,
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
    assert response.json()["error"]["correlationId"] == CORRELATION_ID
    assert not Purchase.objects.exists()
    assert not Ticket.objects.exists()
