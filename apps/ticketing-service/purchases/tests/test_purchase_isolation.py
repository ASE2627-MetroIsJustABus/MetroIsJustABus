"""Cross-account passenger isolation tests for ticket purchases (FR-102, MET-79)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from unittest.mock import Mock

import pytest
from rest_framework.test import APIClient

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

PURCHASES_URL = "/api/ticketing/v1/purchases"


def _create_purchase_payload(
    ticket_type: TicketType,
    *,
    extra: dict[str, str] | None = None,
) -> dict[str, object]:
    """Build a valid purchase request payload, optionally injecting extra fields."""
    payload: dict[str, object] = {
        "ticketTypeId": str(ticket_type.id),
        "expectedPriceCents": ticket_type.price_cents,
        "paymentMethodToken": "tok_isolation_01",
    }
    if extra:
        payload.update(extra)
    return payload


@pytest.mark.req("FR-102")
def test_two_passengers_cross_account_purchase_isolation_and_spoofed_owner(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
    ticket_type: TicketType,
    payment: Mock,
) -> None:
    """Verify cross-account purchase lookups fail and spoofed passengerId payloads bind to caller."""
    passenger_a = uuid.uuid4()
    passenger_b = uuid.uuid4()
    client_a = api_client_for(passenger_a, "passenger")
    client_b = api_client_for(passenger_b, "passenger")
    staff = api_client_for(uuid.uuid4(), "staff")

    create_a = client_a.post(
        PURCHASES_URL,
        _create_purchase_payload(ticket_type),
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert create_a.status_code == 201
    purchase_a_id = create_a.json()["id"]

    # Visitor and staff are denied on detail lookup as well as creation.
    assert APIClient().get(f"{PURCHASES_URL}/{purchase_a_id}").status_code == 401
    assert staff.get(f"{PURCHASES_URL}/{purchase_a_id}").status_code == 403

    # Passenger B swapping purchase ID is denied with 404 PURCHASE_NOT_FOUND.
    cross_get = client_b.get(f"{PURCHASES_URL}/{purchase_a_id}")
    assert cross_get.status_code == 404
    assert cross_get.json()["error"]["code"] == "PURCHASE_NOT_FOUND"

    # Passenger B attempting to spoof passengerId in body still owns the created purchase/ticket.
    spoof_create = client_b.post(
        PURCHASES_URL,
        _create_purchase_payload(ticket_type, extra={"passengerId": str(passenger_a)}),
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert spoof_create.status_code == 201
    purchase_b = Purchase.objects.get(id=spoof_create.json()["id"])
    ticket_b = Ticket.objects.get(id=spoof_create.json()["ticketId"])
    assert purchase_b.passenger_id == passenger_b
    assert ticket_b.passenger_id == passenger_b
    assert payment.pay.call_count == 2
