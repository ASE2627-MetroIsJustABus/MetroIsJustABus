"""Unit and integration tests for ticket lifecycle states and transitions (FR-035)."""

import uuid
from datetime import UTC, datetime

import pytest

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.exceptions import InvalidTicketTransition
from tickets.lifecycle import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATUSES,
    cancel_ticket,
    expire_ticket,
    get_allowed_next_statuses,
    is_terminal_status,
    is_transition_allowed,
    record_ticket_issuance,
    transition_ticket_status,
    validate_transition,
)
from tickets.models import Ticket, TicketStateChange
from tickets.services import apply_successful_validation_state

pytestmark = [pytest.mark.req("FR-035")]

ALL_STATES = [
    Ticket.Status.ISSUED,
    Ticket.Status.ACTIVE,
    Ticket.Status.USED_UP,
    Ticket.Status.EXPIRED,
    Ticket.Status.CANCELLED,
]


def _create_ticket(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    *,
    status: str = Ticket.Status.ISSUED,
    remaining_journeys: int | None = 5,
) -> Ticket:
    """Create a persisted Purchase and Ticket fixture for lifecycle integration tests."""
    now = datetime(2026, 12, 5, 10, 0, 0, tzinfo=UTC)
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint=uuid.uuid4().hex,
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_test",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="corr-setup",
    )
    return Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        status=status,
        issued_at=now,
        remaining_journeys=remaining_journeys,
    )


@pytest.mark.unit
def test_all_lifecycle_states_and_terminal_statuses_are_explicitly_defined() -> None:
    """Verify every Ticket.Status has an explicit entry in ALLOWED_TRANSITIONS and TERMINAL_STATUSES."""
    for state in ALL_STATES:
        assert state in ALLOWED_TRANSITIONS
    assert TERMINAL_STATUSES == frozenset({Ticket.Status.USED_UP, Ticket.Status.EXPIRED, Ticket.Status.CANCELLED})
    for terminal in TERMINAL_STATUSES:
        assert is_terminal_status(terminal) is True
        assert get_allowed_next_statuses(terminal) == frozenset()
    assert is_terminal_status(Ticket.Status.ISSUED) is False
    assert is_terminal_status(Ticket.Status.ACTIVE) is False


@pytest.mark.unit
@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        (None, Ticket.Status.ISSUED),
        (Ticket.Status.ISSUED, Ticket.Status.ACTIVE),
        (Ticket.Status.ISSUED, Ticket.Status.USED_UP),
        (Ticket.Status.ISSUED, Ticket.Status.EXPIRED),
        (Ticket.Status.ISSUED, Ticket.Status.CANCELLED),
        (Ticket.Status.ACTIVE, Ticket.Status.USED_UP),
        (Ticket.Status.ACTIVE, Ticket.Status.EXPIRED),
        (Ticket.Status.ACTIVE, Ticket.Status.CANCELLED),
    ],
)
def test_allowed_transitions_succeed(from_status: str | None, to_status: str) -> None:
    """Verify every permitted lifecycle transition is accepted by validate_transition."""
    assert is_transition_allowed(from_status, to_status) is True
    validate_transition(from_status, to_status)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        (None, Ticket.Status.ACTIVE),
        (None, Ticket.Status.USED_UP),
        (Ticket.Status.ISSUED, Ticket.Status.ISSUED),
        (Ticket.Status.ACTIVE, Ticket.Status.ISSUED),
        (Ticket.Status.ACTIVE, Ticket.Status.ACTIVE),
        (Ticket.Status.USED_UP, Ticket.Status.ACTIVE),
        (Ticket.Status.USED_UP, Ticket.Status.EXPIRED),
        (Ticket.Status.USED_UP, Ticket.Status.CANCELLED),
        (Ticket.Status.EXPIRED, Ticket.Status.ACTIVE),
        (Ticket.Status.EXPIRED, Ticket.Status.USED_UP),
        (Ticket.Status.CANCELLED, Ticket.Status.ISSUED),
        (Ticket.Status.CANCELLED, Ticket.Status.ACTIVE),
        ("UNKNOWN", Ticket.Status.ACTIVE),
    ],
)
def test_disallowed_transitions_raise_invalid_ticket_transition(from_status: str | None, to_status: str) -> None:
    """Verify disallowed lifecycle transitions are rejected with InvalidTicketTransition."""
    assert is_transition_allowed(from_status, to_status) is False
    with pytest.raises(InvalidTicketTransition) as exc_info:
        validate_transition(from_status, to_status)
    assert exc_info.value.code == "INVALID_TICKET_TRANSITION"
    assert exc_info.value.http_status == 409
    assert exc_info.value.detail == {"fromStatus": from_status, "toStatus": to_status}


@pytest.mark.integration
@pytest.mark.django_db
def test_record_ticket_issuance_creates_purchase_state_change(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify record_ticket_issuance records None -> ISSUED with PURCHASE reason."""
    ticket = _create_ticket(passenger_id, ticket_type, status=Ticket.Status.ISSUED)
    change = record_ticket_issuance(ticket, correlation_id="corr-purchase-1")

    assert change.from_status is None
    assert change.to_status == Ticket.Status.ISSUED
    assert change.reason == TicketStateChange.Reason.PURCHASE
    assert change.correlation_id == "corr-purchase-1"
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 1


@pytest.mark.integration
@pytest.mark.django_db
def test_valid_transitions_update_ticket_and_record_history(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify expire_ticket and cancel_ticket persist state changes and bump ticket version."""
    issued_to_expired = _create_ticket(passenger_id, ticket_type, status=Ticket.Status.ISSUED)
    expiry_change = expire_ticket(issued_to_expired, correlation_id="corr-exp-1")
    issued_to_expired.refresh_from_db()
    assert issued_to_expired.status == Ticket.Status.EXPIRED
    assert issued_to_expired.version == 2
    assert expiry_change.from_status == Ticket.Status.ISSUED
    assert expiry_change.to_status == Ticket.Status.EXPIRED
    assert expiry_change.reason == TicketStateChange.Reason.EXPIRY

    active_to_cancelled = _create_ticket(passenger_id, ticket_type, status=Ticket.Status.ACTIVE)
    cancel_change = cancel_ticket(active_to_cancelled, correlation_id="corr-cancel-1")
    active_to_cancelled.refresh_from_db()
    assert active_to_cancelled.status == Ticket.Status.CANCELLED
    assert active_to_cancelled.version == 2
    assert cancel_change.from_status == Ticket.Status.ACTIVE
    assert cancel_change.to_status == Ticket.Status.CANCELLED
    assert cancel_change.reason == TicketStateChange.Reason.CANCELLATION


@pytest.mark.integration
@pytest.mark.django_db
def test_invalid_transition_rejects_without_corrupting_ticket_state(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify invalid transitions raise InvalidTicketTransition and leave DB and in-memory state intact."""
    ticket = _create_ticket(passenger_id, ticket_type, status=Ticket.Status.USED_UP, remaining_journeys=0)

    with pytest.raises(InvalidTicketTransition):
        transition_ticket_status(
            ticket,
            to_status=Ticket.Status.ACTIVE,
            reason=TicketStateChange.Reason.VALIDATION,
            correlation_id="corr-bad-1",
        )

    assert ticket.status == Ticket.Status.USED_UP
    assert ticket.version == 1
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.USED_UP
    assert ticket.remaining_journeys == 0
    assert ticket.version == 1
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 0


@pytest.mark.integration
@pytest.mark.django_db
def test_apply_successful_validation_state_rejects_terminal_ticket_without_corruption(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify validation state application rejects terminal tickets before mutating entitlement."""
    ticket = _create_ticket(passenger_id, ticket_type, status=Ticket.Status.CANCELLED, remaining_journeys=5)

    with pytest.raises(InvalidTicketTransition):
        apply_successful_validation_state(
            ticket,
            decided_at=datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC),
            correlation_id="corr-val-bad",
        )

    assert ticket.status == Ticket.Status.CANCELLED
    assert ticket.remaining_journeys == 5
    assert ticket.version == 1
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.CANCELLED
    assert ticket.remaining_journeys == 5
    assert ticket.version == 1
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 0
