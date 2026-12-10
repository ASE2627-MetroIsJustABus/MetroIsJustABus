"""FR-048: validity rules are data, so a new ticket type needs no code (MET-40).

Two ticket types the code has never been tested with are created only through the staff API (FR-080), with terms
keys the evaluator already supports (tickets/validity.py: journeys, period_minutes, expires_at). Tickets are bought
through the purchase service, so the terms reach the ticket as the immutable purchase snapshot (FR-081). Validations
run at chosen server times (decided_at, D-02). Boundaries follow the approved rule table
(docs/decisions/fr-041-ticket-validity-decision-table.md): half-open [start, end), so a use exactly at the limit is
rejected.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.test import APIClient

from common.clock import Clock
from purchases import services as purchase_services
from purchases.clients import PaymentOutcome, PaymentResult
from tickets import services
from tickets.models import Ticket, Validator

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-048")]

STAFF_TICKET_TYPES_URL = "/api/ticketing/v1/staff/ticket-types"
T0 = datetime(2026, 12, 14, 8, 0, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)


class _FixedClock(Clock):
    def __init__(self, fixed_now: datetime) -> None:
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        return self._fixed_now


class _ApprovingPayment:
    """Payment client double: every charge is approved (the payment step is not under test here)."""

    def pay(self, **_kwargs: object) -> PaymentResult:
        return PaymentResult(PaymentOutcome.APPROVED, payment_id=str(uuid.uuid4()))


@pytest.fixture
def staff_client(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> APIClient:
    return api_client_for(uuid.uuid4(), "staff")


def _create_type(staff_client: APIClient, code: str, terms: dict[str, object]) -> dict[str, object]:
    response = staff_client.post(
        STAFF_TICKET_TYPES_URL,
        {"code": code, "name": code, "description": "FR-048 test type", "priceCents": 300, "currency": "EUR",
         "terms": terms},
        format="json",
    )  # fmt: skip
    assert response.status_code == 201, response.content
    return response.json()


def _buy(ticket_type: dict[str, object]) -> Ticket:
    outcome = purchase_services.create_purchase(
        purchase_services.PurchaseRequest(
            passenger_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=uuid.UUID(str(ticket_type["id"])),
            expected_price_cents=int(str(ticket_type["priceCents"])),
            payment_method_token="sim_approve",
        ),
        payment_client=_ApprovingPayment(),  # type: ignore[arg-type]
        correlation_id="fr048-test",
    )
    assert outcome.http_status == 201
    return Ticket.objects.get(purchase_id=outcome.purchase_id)


def _validate(ticket: Ticket, validator: Validator, at: datetime) -> tuple[str, str | None]:
    outcome = services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id, validator_id=validator.id, used_at=at, idempotency_key=uuid.uuid4()
        ),
        clock=_FixedClock(at),
    )
    return outcome.result, outcome.reason


def test_new_type_three_journeys_within_90_minutes_of_first_use(
    staff_client: APIClient, active_validator: Validator
) -> None:
    ticket_type = _create_type(staff_client, "TRIPLE_90", {"journeys": 3, "period_minutes": 90})
    ticket = _buy(ticket_type)
    assert ticket.terms_snapshot == {"journeys": 3, "period_minutes": 90}
    assert (ticket.status, ticket.remaining_journeys) == (Ticket.Status.ISSUED, 3)

    assert _validate(ticket, active_validator, T0) == ("ACCEPTED", None)
    ticket.refresh_from_db()
    assert (ticket.status, ticket.remaining_journeys) == (Ticket.Status.ACTIVE, 2)
    assert ticket.activated_at == T0
    assert ticket.valid_until == T0 + timedelta(minutes=90)

    assert _validate(ticket, active_validator, T0 + timedelta(minutes=30)) == ("ACCEPTED", None)
    assert _validate(ticket, active_validator, T0 + timedelta(minutes=90) - SECOND) == ("ACCEPTED", None)
    ticket.refresh_from_db()
    assert (ticket.status, ticket.remaining_journeys) == (Ticket.Status.USED_UP, 0)

    # Fourth use inside the period: the journeys ran out.
    assert _validate(ticket, active_validator, T0 + timedelta(minutes=90) - SECOND) == (
        "REJECTED",
        "NO_JOURNEYS_LEFT",
    )


def test_new_type_period_boundary_is_half_open(staff_client: APIClient, active_validator: Validator) -> None:
    ticket_type = _create_type(staff_client, "TRIPLE_90_B", {"journeys": 3, "period_minutes": 90})
    ticket = _buy(ticket_type)

    assert _validate(ticket, active_validator, T0) == ("ACCEPTED", None)
    assert _validate(ticket, active_validator, T0 + timedelta(minutes=90) - SECOND) == ("ACCEPTED", None)
    # A journey is left, but the 90-minute period ended: EXPIRED takes precedence over journeys (FR-041).
    assert _validate(ticket, active_validator, T0 + timedelta(minutes=90)) == ("REJECTED", "EXPIRED")
    assert _validate(ticket, active_validator, T0 + timedelta(minutes=90) + SECOND) == ("REJECTED", "EXPIRED")
    ticket.refresh_from_db()
    assert ticket.remaining_journeys == 1


def test_new_type_unlimited_day_pass_with_absolute_expiry(staff_client: APIClient, active_validator: Validator) -> None:
    expires_at = T0 + timedelta(hours=6)
    ticket_type = _create_type(
        staff_client, "DAY_UNLIMITED", {"period_minutes": 1440, "expires_at": expires_at.isoformat()}
    )
    ticket = _buy(ticket_type)
    assert ticket.remaining_journeys is None  # no "journeys" key: unlimited

    for offset in (timedelta(0), timedelta(minutes=10), timedelta(hours=1), timedelta(hours=3)):
        assert _validate(ticket, active_validator, T0 + offset) == ("ACCEPTED", None)
    ticket.refresh_from_db()
    assert (ticket.status, ticket.remaining_journeys) == (Ticket.Status.ACTIVE, None)
    # valid_until = min(first use + 1 day, absolute expiry)
    assert ticket.valid_until == expires_at

    assert _validate(ticket, active_validator, expires_at - SECOND) == ("ACCEPTED", None)
    assert _validate(ticket, active_validator, expires_at) == ("REJECTED", "EXPIRED")
    assert _validate(ticket, active_validator, expires_at + SECOND) == ("REJECTED", "EXPIRED")


def test_new_type_unused_ticket_is_rejected_after_absolute_expiry(
    staff_client: APIClient, active_validator: Validator
) -> None:
    expires_at = T0 + timedelta(hours=6)
    ticket_type = _create_type(
        staff_client, "DAY_UNLIMITED_B", {"period_minutes": 1440, "expires_at": expires_at.isoformat()}
    )
    ticket = _buy(ticket_type)

    assert _validate(ticket, active_validator, expires_at) == ("REJECTED", "EXPIRED")
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ISSUED  # rejected uses never change the ticket


def test_changing_the_type_after_purchase_does_not_change_an_issued_ticket(
    staff_client: APIClient, active_validator: Validator
) -> None:
    ticket_type = _create_type(staff_client, "TRIPLE_90_C", {"journeys": 3, "period_minutes": 90})
    old_ticket = _buy(ticket_type)

    edit = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{ticket_type['id']}", {"terms": {"journeys": 1, "period_minutes": 10}}, format="json"
    )
    assert edit.status_code == 200
    new_ticket = _buy(edit.json())

    old_ticket.refresh_from_db()
    assert old_ticket.terms_snapshot == {"journeys": 3, "period_minutes": 90}
    assert new_ticket.terms_snapshot == {"journeys": 1, "period_minutes": 10}

    # The old ticket still allows 3 journeys within 90 minutes.
    for minutes in (0, 20, 40):
        assert _validate(old_ticket, active_validator, T0 + timedelta(minutes=minutes)) == ("ACCEPTED", None)
    # The new ticket follows the edited terms: one journey, and it is valid for 10 minutes only.
    assert _validate(new_ticket, active_validator, T0) == ("ACCEPTED", None)
    assert _validate(new_ticket, active_validator, T0 + timedelta(minutes=5)) == ("REJECTED", "NO_JOURNEYS_LEFT")


@pytest.mark.parametrize(
    "terms",
    [
        {"journeys": 0},
        {"period_minutes": -90},
        {"journeys": "three"},
        {"expires_at": "not-a-date"},
        {"valid_from": "2026-12-14T10:00:00Z", "expires_at": "2026-12-14T09:00:00Z"},
    ],
)
def test_staff_cannot_create_a_type_with_invalid_values_for_supported_terms(
    staff_client: APIClient, terms: dict[str, object]
) -> None:
    response = staff_client.post(
        STAFF_TICKET_TYPES_URL,
        {"code": "BAD_TERMS", "name": "Bad", "description": "x", "priceCents": 100, "currency": "EUR", "terms": terms},
        format="json",
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_TICKET_TYPE_DATA"
