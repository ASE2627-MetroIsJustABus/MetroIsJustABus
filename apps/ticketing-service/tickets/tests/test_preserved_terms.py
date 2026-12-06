"""Unit and integration tests for preserving issued-ticket terms across ticket-type changes (FR-081)."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from rest_framework.test import APIClient

from outbox.models import OutboxEvent
from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from purchases.models import Purchase
from purchases.services import finalize_approved
from ticket_types.models import TicketType
from ticket_types.services import TicketTypeUpdate, apply_ticket_type_changes
from tickets.models import Ticket, Validator
from tickets.terms import IssuedTicketTerms, extract_issued_terms, has_preserved_terms, snapshot_terms

pytestmark = [pytest.mark.req("FR-081"), pytest.mark.req("FR-075")]

STAFF_TICKET_TYPES_URL = "/api/ticketing/v1/staff/ticket-types"
PURCHASES_URL = "/api/ticketing/v1/purchases"
TICKETS_URL = "/api/ticketing/v1/tickets"
VALIDATIONS_URL = "/api/ticketing/v1/validations"


@pytest.fixture
def staff_client(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> APIClient:
    """Return an APIClient authenticated as an operational staff member."""
    return api_client_for(uuid.uuid4(), "staff")


def _mock_payment_outcome(
    monkeypatch: pytest.MonkeyPatch,
    *,
    outcome: PaymentOutcome = PaymentOutcome.APPROVED,
) -> Mock:
    """Stub purchases.api.views.get_payment_client to return the configured payment outcome."""
    payment = Mock(spec=PaymentClient)
    payment.pay.side_effect = lambda **_: PaymentResult(
        outcome,
        payment_id=f"pay_{uuid.uuid4()}" if outcome is PaymentOutcome.APPROVED else None,
    )
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: payment)
    return payment


def _create_staff_ticket_type(
    staff_client: APIClient,
    *,
    code: str,
    name: str,
    description: str,
    price_cents: int,
    currency: str,
    terms: dict[str, Any],
) -> dict[str, Any]:
    """Create a ticket type through the staff HTTP API and return the response body."""
    response = staff_client.post(
        STAFF_TICKET_TYPES_URL,
        {
            "code": code,
            "name": name,
            "description": description,
            "priceCents": price_cents,
            "currency": currency,
            "terms": terms,
        },
        format="json",
    )
    assert response.status_code == 201
    return dict(response.json())


def _submit_purchase(
    client: APIClient,
    *,
    ticket_type_id: str,
    expected_price_cents: int,
    expected_status: int = 201,
) -> dict[str, Any]:
    """Submit a ticket purchase through the HTTP API and return the JSON payload."""
    response = client.post(
        PURCHASES_URL,
        {
            "ticketTypeId": ticket_type_id,
            "expectedPriceCents": expected_price_cents,
            "paymentMethodToken": "sim_approve",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID="corr-fr081",
    )
    assert response.status_code == expected_status
    return dict(response.json())


def _validate(
    validator_client: APIClient,
    *,
    ticket_id: str,
    validator: Validator,
    used_at: datetime,
) -> dict[str, Any]:
    """Submit an entrance validation request at used_at and return the decision payload."""
    response = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": ticket_id, "validatorId": str(validator.id), "usedAt": used_at.isoformat()},
        format="json",
    )
    assert response.status_code == 200
    return dict(response.json())


@pytest.mark.unit
def test_snapshot_terms_deep_copies_nested_structures() -> None:
    """Verify snapshot_terms isolates issued terms from subsequent nested mutations."""
    stop_a = str(uuid.uuid4())
    original: dict[str, Any] = {"journeys": 5, "allowed_stop_ids": [stop_a]}
    copied = snapshot_terms(original)

    original["journeys"] = 1
    original["allowed_stop_ids"].append(str(uuid.uuid4()))

    assert copied == {"journeys": 5, "allowed_stop_ids": [stop_a]}


@pytest.mark.unit
def test_extract_and_has_preserved_terms_compare_snapshot_and_price() -> None:
    """Verify extract_issued_terms isolates snapshot copies and detects commercial or usage drift."""
    original_terms = {"journeys": 4, "allowed_stop_ids": ["stop-a"]}
    ticket = Ticket(
        purchase_id=uuid.uuid4(),
        passenger_id=uuid.uuid4(),
        ticket_type_id=uuid.uuid4(),
        terms_snapshot=original_terms,
        price_cents=750,
        currency="EUR",
        issued_at=datetime(2026, 12, 5, 12, 0, tzinfo=UTC),
    )
    expected = IssuedTicketTerms(price_cents=750, currency="EUR", terms={"journeys": 4, "allowed_stop_ids": ["stop-a"]})

    extracted = extract_issued_terms(ticket)
    assert extracted == expected
    assert has_preserved_terms(ticket, expected) is True

    extracted.terms["allowed_stop_ids"].append("stop-b")
    assert ticket.terms_snapshot["allowed_stop_ids"] == ["stop-a"]
    assert (
        has_preserved_terms(ticket, IssuedTicketTerms(price_cents=900, currency="EUR", terms=original_terms)) is False
    )
    assert (
        has_preserved_terms(ticket, IssuedTicketTerms(price_cents=750, currency="USD", terms=original_terms)) is False
    )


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
@pytest.mark.req("FR-080")
def test_staff_edit_and_retire_preserve_already_issued_ticket_terms(
    monkeypatch: pytest.MonkeyPatch,
    staff_client: APIClient,
    passenger: APIClient,
) -> None:
    """Purchase a ticket, edit and retire its type via staff API, and verify the ticket keeps original terms."""
    _mock_payment_outcome(monkeypatch, outcome=PaymentOutcome.APPROVED)
    original_terms = {"journeys": 5, "period_minutes": 120}
    created = _create_staff_ticket_type(
        staff_client,
        code=f"FLEX-{uuid.uuid4().hex[:6]}",
        name="5-Journey Flex",
        description="Five journeys within 2 hours.",
        price_cents=750,
        currency="EUR",
        terms=original_terms,
    )
    type_id = str(created["id"])

    purchase_body = _submit_purchase(passenger, ticket_type_id=type_id, expected_price_cents=750)
    ticket_id = str(purchase_body["ticketId"])
    expected_terms = IssuedTicketTerms(price_cents=750, currency="EUR", terms=original_terms)

    edit_resp = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{type_id}",
        {"priceCents": 1200, "currency": "USD", "terms": {"journeys": 1, "period_minutes": 30}},
        format="json",
    )
    assert edit_resp.status_code == 200

    retire_resp = staff_client.post(f"{STAFF_TICKET_TYPES_URL}/{type_id}/retire", format="json")
    assert retire_resp.status_code == 200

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
@pytest.mark.req("FR-080")
@pytest.mark.req("FR-041")
def test_old_and_new_tickets_validate_against_their_respective_agreed_terms(
    monkeypatch: pytest.MonkeyPatch,
    staff_client: APIClient,
    passenger: APIClient,
    validator_client: APIClient,
) -> None:
    """Issue and activate a ticket, edit its type via staff API, issue another, and validate both."""
    _mock_payment_outcome(monkeypatch, outcome=PaymentOutcome.APPROVED)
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

    created = _create_staff_ticket_type(
        staff_client,
        code=f"ZONE-{uuid.uuid4().hex[:6]}",
        name="Zone Ticket",
        description="Valid at configured stops.",
        price_cents=400,
        currency="EUR",
        terms={"journeys": 3, "period_minutes": 120, "allowed_stop_ids": [str(stop_a)]},
    )
    type_id = str(created["id"])

    old_ticket_id = str(_submit_purchase(passenger, ticket_type_id=type_id, expected_price_cents=400)["ticketId"])
    t0 = datetime(2026, 12, 5, 14, 0, 0, tzinfo=UTC)

    # Activate old ticket before staff edits its type.
    first_use = _validate(validator_client, ticket_id=old_ticket_id, validator=validator_a, used_at=t0)
    assert first_use["result"] == "ACCEPTED"

    edit_resp = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{type_id}",
        {"priceCents": 600, "terms": {"journeys": 1, "period_minutes": 30, "allowed_stop_ids": [str(stop_b)]}},
        format="json",
    )
    assert edit_resp.status_code == 200

    new_ticket_id = str(_submit_purchase(passenger, ticket_type_id=type_id, expected_price_cents=600)["ticketId"])
    t_after_new_period = t0 + timedelta(minutes=45)

    # Old ticket retains stop A, 3 total journeys, and 120-minute window (> 30-minute updated period).
    old_at_b = _validate(validator_client, ticket_id=old_ticket_id, validator=validator_b, used_at=t_after_new_period)
    assert old_at_b["result"] == "REJECTED"
    assert old_at_b["reason"] == "INVALID_CONTEXT"

    old_at_a = _validate(validator_client, ticket_id=old_ticket_id, validator=validator_a, used_at=t_after_new_period)
    assert old_at_a["result"] == "ACCEPTED"

    old_ticket = Ticket.objects.get(id=old_ticket_id)
    assert old_ticket.status == Ticket.Status.ACTIVE
    assert old_ticket.remaining_journeys == 1
    assert old_ticket.price_cents == 400

    # New ticket enforces the updated 1-journey, stop B terms.
    new_at_a = _validate(validator_client, ticket_id=new_ticket_id, validator=validator_a, used_at=t_after_new_period)
    assert new_at_a["result"] == "REJECTED"
    assert new_at_a["reason"] == "INVALID_CONTEXT"

    new_at_b = _validate(validator_client, ticket_id=new_ticket_id, validator=validator_b, used_at=t_after_new_period)
    assert new_at_b["result"] == "ACCEPTED"

    new_ticket = Ticket.objects.get(id=new_ticket_id)
    assert new_ticket.status == Ticket.Status.USED_UP
    assert new_ticket.remaining_journeys == 0
    assert new_ticket.price_cents == 600

    new_reuse = _validate(
        validator_client,
        ticket_id=new_ticket_id,
        validator=validator_b,
        used_at=t_after_new_period + timedelta(minutes=5),
    )
    assert new_reuse["result"] == "REJECTED"
    assert new_reuse["reason"] == "NO_JOURNEYS_LEFT"


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.req("FR-036")
@pytest.mark.req("FR-080")
def test_staff_edit_and_retire_during_pending_purchase_preserve_issued_terms(
    monkeypatch: pytest.MonkeyPatch,
    staff_client: APIClient,
    passenger: APIClient,
) -> None:
    """Edit and retire a type via staff API while a purchase is PENDING and verify finalization keeps snapshot."""
    _mock_payment_outcome(monkeypatch, outcome=PaymentOutcome.UNCERTAIN)
    original_terms = {"journeys": 2, "period_minutes": 90}
    created = _create_staff_ticket_type(
        staff_client,
        code=f"PEND-{uuid.uuid4().hex[:6]}",
        name="Pending Snapshot Pass",
        description="Two journeys within 90 minutes.",
        price_cents=550,
        currency="EUR",
        terms=original_terms,
    )
    type_id = str(created["id"])

    pending = _submit_purchase(passenger, ticket_type_id=type_id, expected_price_cents=550, expected_status=202)
    purchase_id = str(pending["id"])

    edit_resp = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{type_id}",
        {"priceCents": 990, "currency": "USD", "terms": {"journeys": 10}},
        format="json",
    )
    assert edit_resp.status_code == 200
    retire_resp = staff_client.post(f"{STAFF_TICKET_TYPES_URL}/{type_id}/retire", format="json")
    assert retire_resp.status_code == 200

    completed = finalize_approved(uuid.UUID(purchase_id), payment_id=f"pay_{uuid.uuid4()}")
    assert completed.status == Purchase.Status.COMPLETED

    purchase_detail = passenger.get(f"{PURCHASES_URL}/{purchase_id}")
    assert purchase_detail.status_code == 200
    detail_body = purchase_detail.json()
    assert detail_body["status"] == Purchase.Status.COMPLETED
    assert detail_body["priceCents"] == 550
    assert detail_body["currency"] == "EUR"

    ticket = Ticket.objects.get(id=detail_body["ticketId"])
    assert has_preserved_terms(
        ticket,
        IssuedTicketTerms(price_cents=550, currency="EUR", terms=original_terms),
    )

    outbox_event = OutboxEvent.objects.get()
    assert outbox_event.body["payload"]["priceCents"] == 550
    assert outbox_event.body["payload"]["currency"] == "EUR"
