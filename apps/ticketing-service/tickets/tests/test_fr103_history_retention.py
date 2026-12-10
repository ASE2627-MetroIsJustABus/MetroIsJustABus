"""FR-103: ticket, purchase and validation history stays queryable after the ticket type is retired (A-09, MET-80).

A ticket is used, rejected after expiry, and its ticket type is then edited and retired. The passenger and staff
reads afterwards still show the issued terms, every state change and every validation attempt.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.test import APIClient

from common.clock import Clock
from purchases.models import Purchase
from ticket_types import services as ticket_type_services
from ticket_types.models import TicketType
from tickets import services
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator
from tickets.tests.test_validation_api import _create_issued_ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-103")]

T0 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=UTC)
ISSUED_TERMS = {"journeys": 2, "expires_at": (T0 + timedelta(hours=1)).isoformat()}


class _FixedClock(Clock):
    def __init__(self, fixed_now: datetime) -> None:
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        return self._fixed_now


def _validate(ticket: Ticket, validator: Validator, at: datetime) -> None:
    services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id, validator_id=validator.id, used_at=at, idempotency_key=uuid.uuid4()
        ),
        clock=_FixedClock(at),
    )


@pytest.fixture
def retired_history(passenger_id: uuid.UUID, active_validator: Validator) -> Ticket:
    """One accepted use and one rejected use after expiry; then the type changes terms and is retired."""
    ticket_type = TicketType.objects.create(
        code=f"HIST-{uuid.uuid4().hex[:6]}",
        name="Two journeys, one hour",
        description="History fixture",
        price_cents=350,
        currency="EUR",
        terms=ISSUED_TERMS,
    )
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    _validate(ticket, active_validator, T0)
    _validate(ticket, active_validator, T0 + timedelta(hours=2))
    ticket_type_services.update_ticket_type(
        ticket_type.id, ticket_type_services.TicketTypeUpdate(price_cents=900, terms={"journeys": 9})
    )
    ticket_type_services.retire_ticket_type(ticket_type.id)
    ticket.refresh_from_db()
    return ticket


def test_retired_type_leaves_the_passenger_ticket_with_its_issued_terms(
    passenger: APIClient, retired_history: Ticket
) -> None:
    response = passenger.get(f"/api/ticketing/v1/tickets/{retired_history.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["terms"] == ISSUED_TERMS
    assert (body["priceCents"], body["currency"]) == (350, "EUR")
    assert TicketType.objects.get(id=retired_history.ticket_type_id).status == TicketType.Status.RETIRED


def test_retired_type_leaves_staff_ticket_state_changes_and_validations_queryable(
    api_client_for: Callable[[uuid.UUID, str], APIClient], retired_history: Ticket
) -> None:
    staff = api_client_for(uuid.uuid4(), "staff")

    body = staff.get(f"/api/ticketing/v1/staff/tickets/{retired_history.id}").json()
    assert body["terms"] == ISSUED_TERMS
    assert body["validations"] == {"total": 2, "accepted": 1, "rejected": 1}
    changes = list(TicketStateChange.objects.filter(ticket=retired_history).order_by("created_at"))
    transitions = [(c["fromStatus"], c["toStatus"]) for c in body["stateChanges"]]
    assert transitions == [(c.from_status, c.to_status) for c in changes]
    assert (Ticket.Status.ISSUED, Ticket.Status.ACTIVE) in transitions  # first accepted use survived retirement

    attempts = staff.get(f"/api/ticketing/v1/staff/tickets/{retired_history.id}/validations").json()["results"]
    assert [(a["result"], a["reason"]) for a in attempts] == [("REJECTED", "EXPIRED"), ("ACCEPTED", None)]
    assert ValidationAttempt.objects.filter(ticket=retired_history).count() == 2
    assert Purchase.objects.filter(id=retired_history.purchase_id).exists()
