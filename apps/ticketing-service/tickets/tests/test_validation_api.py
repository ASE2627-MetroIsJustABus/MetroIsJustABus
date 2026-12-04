import uuid
from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.test import APIClient

from common.clock import Clock
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets import selectors, services
from tickets.models import Ticket, ValidationAttempt, Validator

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

VALIDATIONS_URL = "/api/ticketing/v1/validations"


def _create_issued_ticket(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    *,
    status: str = Ticket.Status.ISSUED,
    remaining_journeys: int | None = None,
    activated_at: datetime | None = None,
    valid_until: datetime | None = None,
    terms_snapshot: dict[str, object] | None = None,
) -> Ticket:
    """Create a ticket for validation intake and validity tests."""
    now = datetime.now(UTC)
    snapshot = ticket_type.terms if terms_snapshot is None else terms_snapshot
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint="validation-test-fp",
        ticket_type=ticket_type,
        terms_snapshot=snapshot,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_test",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="test-corr",
    )
    return Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=purchase.terms_snapshot,
        price_cents=purchase.price_cents,
        currency=purchase.currency,
        status=status,
        issued_at=now,
        remaining_journeys=remaining_journeys,
        activated_at=activated_at,
        valid_until=valid_until,
    )


@pytest.mark.req("FR-040")
def test_accept_valid_entrance_validation_derives_stop_without_line_or_trip(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    used_at = datetime(2026, 12, 3, 10, 15, 0, tzinfo=UTC)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": used_at.isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "ACCEPTED"
    assert body["reason"] is None
    assert body["ticketId"] == str(ticket.id)
    assert body["validatorId"] == str(active_validator.id)
    assert body["stopId"] == str(active_validator.stop_id)

    attempt = ValidationAttempt.objects.get(id=body["attemptId"])
    assert attempt.ticket_id == ticket.id
    assert attempt.validator_id == active_validator.id
    assert attempt.stop_id == active_validator.stop_id
    assert attempt.device_time == used_at
    assert attempt.result == ValidationAttempt.Result.ACCEPTED


@pytest.mark.req("FR-040")
def test_reject_unknown_ticket_records_attempt_with_derived_stop(
    validator_client: APIClient,
    active_validator: Validator,
) -> None:
    unknown_ticket_id = uuid.uuid4()
    used_at = datetime(2026, 12, 3, 10, 20, 0, tzinfo=UTC)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(unknown_ticket_id),
            "validatorId": str(active_validator.id),
            "usedAt": used_at.isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "REJECTED"
    assert body["reason"] == "UNKNOWN_TICKET"
    assert body["ticketId"] == str(unknown_ticket_id)
    assert body["stopId"] == str(active_validator.stop_id)

    attempt = ValidationAttempt.objects.get(id=body["attemptId"])
    assert attempt.ticket is None
    assert attempt.presented_ticket_id == unknown_ticket_id
    assert attempt.stop_id == active_validator.stop_id
    assert attempt.result == ValidationAttempt.Result.REJECTED
    assert attempt.reason == ValidationAttempt.Reason.UNKNOWN_TICKET


@pytest.mark.req("FR-040")
def test_unknown_validator_returns_404_and_records_no_attempt(
    validator_client: APIClient,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    ticket = _create_issued_ticket(passenger_id, ticket_type)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(uuid.uuid4()),
            "usedAt": datetime.now(UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "VALIDATOR_NOT_FOUND"
    assert ValidationAttempt.objects.count() == 0


@pytest.mark.req("FR-040")
def test_inactive_validator_returns_422_and_records_no_attempt(
    validator_client: APIClient,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    inactive = Validator.objects.create(
        stop_id=uuid.uuid4(),
        status=Validator.Status.INACTIVE,
        code=f"VAL-INACT-{uuid.uuid4().hex[:6]}",
    )

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(inactive.id),
            "usedAt": datetime.now(UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATOR_INACTIVE"
    assert ValidationAttempt.objects.count() == 0


@pytest.mark.req("FR-040")
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"validatorId": str(uuid.uuid4()), "usedAt": datetime.now(UTC).isoformat()},
        {"ticketId": str(uuid.uuid4()), "usedAt": datetime.now(UTC).isoformat()},
        {"ticketId": str(uuid.uuid4()), "validatorId": str(uuid.uuid4())},
        {"ticketId": "not-a-uuid", "validatorId": str(uuid.uuid4()), "usedAt": datetime.now(UTC).isoformat()},
    ],
)
def test_missing_or_invalid_fields_return_400(validator_client: APIClient, payload: dict[str, str]) -> None:
    response = validator_client.post(VALIDATIONS_URL, data=payload, format="json")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.req("FR-040")
@pytest.mark.req("NFR-053")
def test_validation_requires_validator_device_token(
    passenger: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    payload = {
        "ticketId": str(ticket.id),
        "validatorId": str(active_validator.id),
        "usedAt": datetime.now(UTC).isoformat(),
    }

    unauthenticated = APIClient().post(VALIDATIONS_URL, data=payload, format="json")
    assert unauthenticated.status_code == 401

    wrong_actor = passenger.post(VALIDATIONS_URL, data=payload, format="json")
    assert wrong_actor.status_code == 401


class _FixedClock(Clock):
    """Deterministic clock for FR-041 time-boundary tests."""

    def __init__(self, fixed_now: datetime) -> None:
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        return self._fixed_now


@pytest.mark.req("FR-041")
def test_reject_cancelled_ticket_even_with_remaining_journeys(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    ticket = _create_issued_ticket(passenger_id, ticket_type, status=Ticket.Status.CANCELLED)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime.now(UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "REJECTED"
    assert body["reason"] == "CANCELLED"


@pytest.mark.req("FR-041")
def test_reject_used_up_ticket_with_no_journeys_left(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    ticket = _create_issued_ticket(
        passenger_id,
        ticket_type,
        status=Ticket.Status.USED_UP,
        remaining_journeys=0,
    )

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime.now(UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "REJECTED"
    assert body["reason"] == "NO_JOURNEYS_LEFT"


@pytest.mark.req("FR-041")
def test_reject_single_journey_ticket_when_prior_accepted_validation_exists(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
) -> None:
    single_type = TicketType.objects.create(
        code=f"SINGLE-{uuid.uuid4().hex[:6]}",
        name="Single Journey",
        description="One journey on any line.",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    ticket = _create_issued_ticket(passenger_id, single_type, status=Ticket.Status.ACTIVE)
    ValidationAttempt.objects.create(
        validator=active_validator,
        stop_id=active_validator.stop_id,
        presented_ticket_id=ticket.id,
        ticket=ticket,
        result=ValidationAttempt.Result.ACCEPTED,
        decided_at=datetime.now(UTC) - timedelta(minutes=5),
    )

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime.now(UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "REJECTED"
    assert body["reason"] == "NO_JOURNEYS_LEFT"


@pytest.mark.req("FR-041")
def test_period_pass_accepts_within_window_and_rejects_at_expiry_boundary(
    active_validator: Validator,
    passenger_id: uuid.UUID,
    period_ticket_type: TicketType,
) -> None:
    activated_at = datetime(2026, 11, 20, 8, 0, 0, tzinfo=UTC)
    ticket = _create_issued_ticket(
        passenger_id,
        period_ticket_type,
        status=Ticket.Status.ACTIVE,
        activated_at=activated_at,
        valid_until=activated_at + timedelta(hours=24),
    )

    within_window = services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id,
            validator_id=active_validator.id,
            used_at=activated_at + timedelta(hours=10),
        ),
        clock=_FixedClock(activated_at + timedelta(hours=10)),
    )
    assert within_window.result == "ACCEPTED"
    assert within_window.reason is None

    # Device time is 2 hours behind, but authoritative server clock is at exact expiry boundary.
    at_expiry = services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id,
            validator_id=active_validator.id,
            used_at=activated_at + timedelta(hours=22),
        ),
        clock=_FixedClock(activated_at + timedelta(hours=24)),
    )
    assert at_expiry.result == "REJECTED"
    assert at_expiry.reason == "EXPIRED"
    assert at_expiry.decided_at == activated_at + timedelta(hours=24)


@pytest.mark.req("FR-041")
def test_accept_valid_ticket_at_different_entrance_stop_without_line_context(
    validator_client: APIClient,
    passenger_id: uuid.UUID,
    period_ticket_type: TicketType,
) -> None:
    other_stop_validator = Validator.objects.create(
        stop_id=uuid.uuid4(),
        status=Validator.Status.ACTIVE,
        code=f"VAL-STOP2-{uuid.uuid4().hex[:6]}",
    )
    ticket = _create_issued_ticket(passenger_id, period_ticket_type, status=Ticket.Status.ISSUED)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(other_stop_validator.id),
            "usedAt": datetime.now(UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "ACCEPTED"
    assert body["stopId"] == str(other_stop_validator.stop_id)


@pytest.mark.req("FR-043")
def test_successful_validation_persists_and_reconciles_with_store_and_ticket_api(
    validator_client: APIClient,
    passenger: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Reconcile accepted validation in both authoritative store and passenger ticket API (FR-043 AC-1, AC-2, AC-3)."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    used_at = datetime(2026, 12, 4, 9, 30, 0, tzinfo=UTC)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": used_at.isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "ACCEPTED"
    assert body["reason"] is None
    attempt_id = uuid.UUID(body["attemptId"])

    # Reconcile against authoritative store via FR-043 selectors.
    stored = selectors.get_successful_validation(attempt_id)
    assert stored is not None
    assert stored.ticket_id == ticket.id
    assert stored.presented_ticket_id == ticket.id
    assert stored.validator_id == active_validator.id
    assert stored.stop_id == active_validator.stop_id
    assert stored.device_time == used_at
    assert stored.decided_at == datetime.fromisoformat(body["decidedAt"])
    assert stored.result == ValidationAttempt.Result.ACCEPTED
    assert stored.reason is None

    # Reconcile against supported passenger API (GET /api/ticketing/v1/tickets/{ticket_id}).
    ticket_response = passenger.get(f"/api/ticketing/v1/tickets/{ticket.id}")
    assert ticket_response.status_code == 200
    history = ticket_response.json()["validationHistory"]
    assert len(history) == 1
    entry = history[0]
    assert entry["id"] == str(attempt_id)
    assert entry["result"] == "ACCEPTED"
    assert entry["reason"] is None
    assert entry["validatorId"] == str(active_validator.id)
    assert entry["stopId"] == str(active_validator.stop_id)
    assert datetime.fromisoformat(entry["deviceTime"]) == used_at
    assert datetime.fromisoformat(entry["decidedAt"]) == stored.decided_at


@pytest.mark.req("FR-043")
def test_multiple_successful_validations_record_distinct_entries_and_exclude_failures(
    validator_client: APIClient,
    passenger: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    period_ticket_type: TicketType,
) -> None:
    """Every successful validation is recorded distinctly; rejected attempts are never recorded as accepted (FR-043)."""
    ticket = _create_issued_ticket(passenger_id, period_ticket_type, status=Ticket.Status.ISSUED)
    second_validator = Validator.objects.create(
        stop_id=uuid.uuid4(),
        status=Validator.Status.ACTIVE,
        code=f"VAL-SECOND-{uuid.uuid4().hex[:6]}",
    )
    first_used_at = datetime(2026, 12, 4, 8, 0, 0, tzinfo=UTC)
    second_used_at = datetime(2026, 12, 4, 8, 45, 0, tzinfo=UTC)

    first_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": first_used_at.isoformat(),
        },
        format="json",
    )
    second_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(second_validator.id),
            "usedAt": second_used_at.isoformat(),
        },
        format="json",
    )

    assert first_res.status_code == 200
    assert second_res.status_code == 200
    first_id = uuid.UUID(first_res.json()["attemptId"])
    second_id = uuid.UUID(second_res.json()["attemptId"])
    assert first_id != second_id

    # Simulate a subsequent failed attempt on a cancelled ticket; must not appear as successful.
    ticket.status = Ticket.Status.CANCELLED
    ticket.save(update_fields=["status", "updated_at"])
    rejected_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 9, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert rejected_res.status_code == 200
    assert rejected_res.json()["result"] == "REJECTED"
    rejected_id = uuid.UUID(rejected_res.json()["attemptId"])

    assert selectors.get_successful_validation(rejected_id) is None
    successful = list(selectors.list_successful_validations(ticket))
    assert {item.id for item in successful} == {first_id, second_id}
    assert all(item.result == ValidationAttempt.Result.ACCEPTED for item in successful)

    ticket_response = passenger.get(f"/api/ticketing/v1/tickets/{ticket.id}")
    assert ticket_response.status_code == 200
    accepted_history = [item for item in ticket_response.json()["validationHistory"] if item["result"] == "ACCEPTED"]
    assert len(accepted_history) == 2
    assert {item["stopId"] for item in accepted_history} == {
        str(active_validator.stop_id),
        str(second_validator.stop_id),
    }


@pytest.mark.req("FR-043")
def test_failed_validation_attempts_are_never_recorded_as_successful(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Unknown or cancelled ticket attempts are rejected and never stored as ACCEPTED (FR-043 AC-2)."""
    cancelled_ticket = _create_issued_ticket(passenger_id, ticket_type, status=Ticket.Status.CANCELLED)

    unknown_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(uuid.uuid4()),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    cancelled_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(cancelled_ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 10, 5, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )

    assert unknown_res.status_code == 200
    assert cancelled_res.status_code == 200
    assert ValidationAttempt.objects.filter(result=ValidationAttempt.Result.ACCEPTED).count() == 0
    assert selectors.get_successful_validation(uuid.UUID(unknown_res.json()["attemptId"])) is None
    assert selectors.get_successful_validation(uuid.UUID(cancelled_res.json()["attemptId"])) is None
    assert list(selectors.list_successful_validations(cancelled_ticket)) == []
