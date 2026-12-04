"""E2E-07 role authorisation and two-passenger isolation tests for ticketing-service (MET-184)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from rest_framework.test import APIClient

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

TICKETS_URL = "/api/ticketing/v1/tickets"
PURCHASES_URL = "/api/ticketing/v1/purchases"


def _seed_ticket_and_purchase(passenger_id: uuid.UUID, ticket_type: TicketType) -> tuple[Purchase, Ticket]:
    """Persist a completed purchase and issued ticket owned by `passenger_id`."""
    now = datetime.now(UTC)
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint="e2e07-fingerprint",
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_e2e07",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="e2e07-corr",
    )
    ticket = Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=purchase.terms_snapshot,
        price_cents=purchase.price_cents,
        currency=purchase.currency,
        status=Ticket.Status.ISSUED,
        issued_at=now,
    )
    return purchase, ticket


def _assert_denied(
    client: APIClient,
    *,
    url: str,
    status_code: int,
    error_code: str,
    forbidden_ids: tuple[str, ...],
) -> None:
    """Assert denial status, error code, and that protected resource IDs are not disclosed."""
    resp = client.get(url)
    assert resp.status_code == status_code
    assert resp.json()["error"]["code"] == error_code
    body = resp.content.decode("utf-8")
    for resource_id in forbidden_ids:
        assert resource_id not in body


@pytest.mark.req("E2E-07", "FR-100", "FR-101", "FR-102", "NFR-050")
def test_e2e_07_ticketing_roles_and_two_passenger_isolation(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
    passenger: APIClient,
    passenger_id: uuid.UUID,
    other_passenger: APIClient,
    ticket_type: TicketType,
) -> None:
    """Verify visitor/staff denial and two-passenger isolation across tickets and purchases."""
    purchase_a, ticket_a = _seed_ticket_and_purchase(passenger_id, ticket_type)
    visitor = APIClient()
    staff = api_client_for(uuid.uuid4(), "staff")
    forbidden = (str(ticket_a.id), str(purchase_a.id), str(passenger_id))

    # 1. Owner can access their own ticket and purchase.
    assert passenger.get(f"{TICKETS_URL}/{ticket_a.id}").status_code == 200
    assert passenger.get(f"{PURCHASES_URL}/{purchase_a.id}").status_code == 200

    # 2. Visitor (401) and staff (403) are denied on passenger ticket and purchase endpoints.
    for url in (
        TICKETS_URL,
        f"{TICKETS_URL}/{ticket_a.id}",
        f"{PURCHASES_URL}/{purchase_a.id}",
    ):
        _assert_denied(visitor, url=url, status_code=401, error_code="NOT_AUTHENTICATED", forbidden_ids=forbidden)
        _assert_denied(staff, url=url, status_code=403, error_code="PERMISSION_DENIED", forbidden_ids=forbidden)

    # 3. Second passenger altering resource IDs and passengerId query params is denied without disclosure.
    list_b = other_passenger.get(f"{TICKETS_URL}?passengerId={passenger_id}")
    assert list_b.status_code == 200
    assert list_b.json()["results"] == []
    assert str(ticket_a.id) not in list_b.content.decode("utf-8")

    _assert_denied(
        other_passenger,
        url=f"{TICKETS_URL}/{ticket_a.id}",
        status_code=404,
        error_code="TICKET_NOT_FOUND",
        forbidden_ids=forbidden,
    )
    _assert_denied(
        other_passenger,
        url=f"{PURCHASES_URL}/{purchase_a.id}",
        status_code=404,
        error_code="PURCHASE_NOT_FOUND",
        forbidden_ids=forbidden,
    )

    # 4. Passenger A's records remain untouched.
    ticket_a.refresh_from_db()
    purchase_a.refresh_from_db()
    assert ticket_a.passenger_id == passenger_id
    assert ticket_a.status == Ticket.Status.ISSUED
    assert purchase_a.passenger_id == passenger_id
    assert purchase_a.status == Purchase.Status.COMPLETED
