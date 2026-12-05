"""Unit and integration tests for preserving issued-ticket terms (FR-081)."""

import uuid
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from rest_framework.test import APIClient

from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from ticket_types.models import TicketType
from ticket_types.services import TicketTypeUpdate, apply_ticket_type_changes, update_ticket_type
from tickets.models import Ticket, Validator
from tickets.terms import IssuedTicketTerms, extract_issued_terms, has_preserved_terms, snapshot_terms

pytestmark = [pytest.mark.req("FR-081")]

PURCHASES_URL = "/api/ticketing/v1/purchases"
TICKETS_URL = "/api/ticketing/v1/tickets"
VALIDATIONS_URL = "/api/ticketing/v1/validations"


def _mock_approved_payment(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Stub the purchase view payment client to return an approved payment."""
    payment = Mock(spec=PaymentClient)
    payment.pay.side_effect = lambda **_: PaymentResult(PaymentOutcome.APPROVED, payment_id=f"pay_{uuid.uuid4()}")
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: payment)
    return payment


def _purchase_ticket(client: APIClient, ticket_type: TicketType) -> str:
    """Purchase a ticket of ticket_type via the HTTP API and return the issued ticket ID."""
    response = client.post(
        PURCHASES_URL,
        {
            "ticketTypeId": str(ticket_type.id),
            "expectedPriceCents": ticket_type.price_cents,
            "paymentMethodToken": "sim_approve",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID="corr-fr081",
    )
    assert response.status_code == 201
    return str(response.json()["ticketId"])


@pytest.mark.unit
def test_snapshot_terms_deep_copies_nested_structures() -> None:
    """Verify snapshot_terms isolates issued terms from subsequent nested mutations."""
    stop_a = str(uuid.uuid4())
    original = {"journeys": 5, "allowed_stop_ids": [stop_a]}
    copied = snapshot_terms(original)

    original["journeys"] = 1
    original["allowed_stop_ids"].append(str(uuid.uuid4()))

    assert copied == {"journeys": 5, "allowed_stop_ids": [stop_a]}


@pytest.mark.unit
def test_apply_ticket_type_changes_updates_only_requested_fields() -> None:
    """Verify apply_ticket_type_changes mutates only provided fields and returns update_fields."""
    ticket_type = TicketType(
        code="UNIT_TYPE",
        name="Original Name",
        description="Original description",
        price_cents=500,
        currency="EUR",
        terms={"journeys": 5},
    )
    update_fields = apply_ticket_type_changes(
        ticket_type,
        TicketTypeUpdate(price_cents=900, terms={"journeys": 2}),
    )

    assert ticket_type.name == "Original Name"
    assert ticket_type.price_cents == 900
    assert ticket_type.terms == {"journeys": 2}
    assert update_fields == ["price_cents", "terms", "updated_at"]


@pytest.mark.integration
@pytest.mark.django_db
def test_editing_ticket_type_does_not_alter_already_purchased_ticket_terms(
    monkeypatch: pytest.MonkeyPatch,
    passenger: APIClient,
) -> None:
    """Purchase a ticket, edit its ticket type, and verify the issued ticket retains original terms (FR-081)."""
    _mock_approved_payment(monkeypatch)
    original_terms = {"journeys": 5, "period_minutes": 120}
    ticket_type = TicketType.objects.create(
        code=f"FLEX-{uuid.uuid4().hex[:6]}",
        name="5-Journey Flex",
        description="Five journeys within 2 hours.",
        price_cents=750,
        currency="EUR",
        terms=original_terms,
    )

    ticket_id = _purchase_ticket(passenger, ticket_type)
    expected_terms = IssuedTicketTerms(price_cents=750, currency="EUR", terms=original_terms)

    update_ticket_type(
        ticket_type.id,
        TicketTypeUpdate(
            price_cents=1200,
            currency="USD",
            terms={"journeys": 1, "period_minutes": 30},
        ),
    )

    ticket = Ticket.objects.get(id=ticket_id)
    assert has_preserved_terms(ticket, expected_terms) is True
    assert extract_issued_terms(ticket) == expected_terms

    api_ticket = passenger.get(f"{TICKETS_URL}/{ticket_id}")
    assert api_ticket.status_code == 200
    body = api_ticket.json()
    assert body["priceCents"] == 750
    assert body["currency"] == "EUR"
    assert body["terms"] == original_terms
    assert body["remainingJourneys"] == 5


@pytest.mark.integration
@pytest.mark.django_db
def test_old_and_new_tickets_validate_against_their_respective_agreed_terms(
    monkeypatch: pytest.MonkeyPatch,
    passenger: APIClient,
    validator_client: APIClient,
) -> None:
    """Issue a ticket, change its type config, issue another, and validate both against their agreed terms (FR-081)."""
    _mock_approved_payment(monkeypatch)
    stop_a = uuid.uuid4()
    stop_b = uuid.uuid4()
    validator_a = Validator.objects.create(
        stop_id=stop_a,
        status=Validator.Status.ACTIVE,
        code=f"VAL-A-{uuid.uuid4().hex[:4]}",
    )
    validator_b = Validator.objects.create(
        stop_id=stop_b,
        status=Validator.Status.ACTIVE,
        code=f"VAL-B-{uuid.uuid4().hex[:4]}",
    )

    ticket_type = TicketType.objects.create(
        code=f"ZONE-{uuid.uuid4().hex[:6]}",
        name="Zone Ticket",
        description="Valid at configured stops.",
        price_cents=400,
        currency="EUR",
        terms={"journeys": 3, "allowed_stop_ids": [str(stop_a)]},
    )

    old_ticket_id = _purchase_ticket(passenger, ticket_type)

    ticket_type = update_ticket_type(
        ticket_type.id,
        TicketTypeUpdate(
            price_cents=600,
            terms={"journeys": 1, "allowed_stop_ids": [str(stop_b)]},
        ),
    )

    new_ticket_id = _purchase_ticket(passenger, ticket_type)
    t0 = datetime(2026, 12, 5, 14, 0, 0, tzinfo=UTC).isoformat()
    t1 = datetime(2026, 12, 5, 14, 5, 0, tzinfo=UTC).isoformat()

    # Old ticket retains 3 journeys and stop A access.
    old_at_b = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": old_ticket_id, "validatorId": str(validator_b.id), "usedAt": t0},
        format="json",
    )
    assert old_at_b.status_code == 200
    assert old_at_b.json()["result"] == "REJECTED"
    assert old_at_b.json()["reason"] == "INVALID_CONTEXT"

    old_at_a = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": old_ticket_id, "validatorId": str(validator_a.id), "usedAt": t0},
        format="json",
    )
    assert old_at_a.status_code == 200
    assert old_at_a.json()["result"] == "ACCEPTED"

    old_ticket = Ticket.objects.get(id=old_ticket_id)
    assert old_ticket.status == Ticket.Status.ACTIVE
    assert old_ticket.remaining_journeys == 2
    assert old_ticket.price_cents == 400

    # New ticket uses the updated 1-journey, stop B terms.
    new_at_a = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": new_ticket_id, "validatorId": str(validator_a.id), "usedAt": t0},
        format="json",
    )
    assert new_at_a.status_code == 200
    assert new_at_a.json()["result"] == "REJECTED"
    assert new_at_a.json()["reason"] == "INVALID_CONTEXT"

    new_at_b = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": new_ticket_id, "validatorId": str(validator_b.id), "usedAt": t0},
        format="json",
    )
    assert new_at_b.status_code == 200
    assert new_at_b.json()["result"] == "ACCEPTED"

    new_ticket = Ticket.objects.get(id=new_ticket_id)
    assert new_ticket.status == Ticket.Status.USED_UP
    assert new_ticket.remaining_journeys == 0
    assert new_ticket.price_cents == 600

    new_reuse = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": new_ticket_id, "validatorId": str(validator_b.id), "usedAt": t1},
        format="json",
    )
    assert new_reuse.status_code == 200
    assert new_reuse.json()["result"] == "REJECTED"
    assert new_reuse.json()["reason"] == "NO_JOURNEYS_LEFT"
