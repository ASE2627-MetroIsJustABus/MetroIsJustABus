"""Cross-account passenger isolation tests for tickets (FR-102, MET-79)."""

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


def _create_ticket_for_passenger(passenger_id: uuid.UUID, ticket_type: TicketType) -> Ticket:
    """Persist a completed purchase and issued ticket owned by `passenger_id`."""
    now = datetime.now(UTC)
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint="isolation-fingerprint",
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_isolation",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="isolation-corr",
    )
    return Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=purchase.terms_snapshot,
        price_cents=purchase.price_cents,
        currency=purchase.currency,
        status=Ticket.Status.ISSUED,
        issued_at=now,
    )


def _assert_non_passenger_denied(staff_client: APIClient, *, method: str, url: str) -> None:
    """Assert that unauthenticated visitors (401) and staff users (403) are denied."""
    visitor_resp = getattr(APIClient(), method)(url)
    assert visitor_resp.status_code == 401
    assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

    staff_resp = getattr(staff_client, method)(url)
    assert staff_resp.status_code == 403
    assert staff_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.req("FR-102")
@pytest.mark.req("NFR-050")
def test_non_passengers_denied_on_ticket_endpoints(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify visitors and staff cannot access any passenger ticket endpoint."""
    ticket = _create_ticket_for_passenger(passenger_id, ticket_type)
    staff = api_client_for(uuid.uuid4(), "staff")

    _assert_non_passenger_denied(staff, method="get", url=TICKETS_URL)
    _assert_non_passenger_denied(staff, method="get", url=f"{TICKETS_URL}/{ticket.id}")


@pytest.mark.req("FR-102")
def test_two_passengers_cross_account_ticket_isolation(
    passenger: APIClient,
    passenger_id: uuid.UUID,
    other_passenger: APIClient,
    other_passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify passenger B cannot view, query-spoof, or mutate passenger A's tickets."""
    ticket_a = _create_ticket_for_passenger(passenger_id, ticket_type)
    ticket_b = _create_ticket_for_passenger(other_passenger_id, ticket_type)

    # Spoofing passengerId as a query parameter never exposes passenger A's tickets.
    list_b = other_passenger.get(f"{TICKETS_URL}?passengerId={passenger_id}")
    assert list_b.status_code == 200
    assert [item["id"] for item in list_b.json()["results"]] == [str(ticket_b.id)]

    # Swapping ticket UUID in the URL path is denied with 404 TICKET_NOT_FOUND.
    detail_b_for_a = other_passenger.get(f"{TICKETS_URL}/{ticket_a.id}")
    assert detail_b_for_a.status_code == 404
    assert detail_b_for_a.json()["error"]["code"] == "TICKET_NOT_FOUND"

    # Mutating HTTP verbs against another passenger's ticket identifier are denied.
    for method in ("post", "patch", "delete"):
        resp = getattr(other_passenger, method)(f"{TICKETS_URL}/{ticket_a.id}", {"status": "CANCELLED"}, format="json")
        assert resp.status_code == 405

    # Passenger A still sees and retains their unaltered ticket.
    detail_a = passenger.get(f"{TICKETS_URL}/{ticket_a.id}")
    assert detail_a.status_code == 200
    ticket_a.refresh_from_db()
    assert ticket_a.passenger_id == passenger_id
    assert ticket_a.status == Ticket.Status.ISSUED
    assert ticket_a.remaining_journeys == 10
