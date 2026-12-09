import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connections
from rest_framework.test import APIClient

from common.clock import Clock
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets import selectors, services
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator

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


@pytest.mark.req("FR-042")
@pytest.mark.parametrize(
    ("case_name", "initial_status", "remaining_journeys", "terms_override", "expected_reason"),
    [
        ("cancelled", Ticket.Status.CANCELLED, 10, None, "CANCELLED"),
        ("expired_status", Ticket.Status.EXPIRED, 5, None, "EXPIRED"),
        (
            "expired_terms_boundary",
            Ticket.Status.ISSUED,
            10,
            {"journeys": 10, "expires_at": "2020-01-01T00:00:00Z"},
            "EXPIRED",
        ),
        ("no_journeys_left_used_up", Ticket.Status.USED_UP, 0, None, "NO_JOURNEYS_LEFT"),
        ("no_journeys_left_zero", Ticket.Status.ACTIVE, 0, None, "NO_JOURNEYS_LEFT"),
        (
            "invalid_context_future_valid_from",
            Ticket.Status.ISSUED,
            10,
            {"journeys": 10, "valid_from": "2099-01-01T00:00:00Z"},
            "INVALID_CONTEXT",
        ),
        (
            "invalid_context_disallowed_stop",
            Ticket.Status.ISSUED,
            10,
            {"journeys": 10, "allowed_stop_ids": [str(uuid.uuid4())]},
            "INVALID_CONTEXT",
        ),
    ],
)
def test_rejected_validation_returns_reason_and_preserves_ticket_entitlement(
    validator_client: APIClient,
    passenger: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    case_name: str,
    initial_status: str,
    remaining_journeys: int | None,
    terms_override: dict[str, object] | None,
    expected_reason: str,
) -> None:
    """Verify every supported rejection reason returns REJECTED and leaves storage and API entitlement unchanged."""
    ticket = _create_issued_ticket(
        passenger_id,
        ticket_type,
        status=initial_status,
        remaining_journeys=remaining_journeys,
        terms_snapshot=terms_override,
    )
    snapshot_before = (
        ticket.status,
        ticket.remaining_journeys,
        ticket.activated_at,
        ticket.valid_until,
        ticket.version,
    )

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200, case_name
    body = response.json()
    assert body["result"] == "REJECTED", case_name
    assert body["reason"] == expected_reason, case_name

    # Reconcile authoritative DB storage: no journey consumed, no activation, no state change.
    ticket.refresh_from_db()
    assert (
        ticket.status,
        ticket.remaining_journeys,
        ticket.activated_at,
        ticket.valid_until,
        ticket.version,
    ) == snapshot_before
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 0
    assert ValidationAttempt.objects.filter(ticket=ticket, result=ValidationAttempt.Result.ACCEPTED).count() == 0

    # Reconcile passenger API view: entitlement remains identical and attempt is recorded as REJECTED.
    ticket_response = passenger.get(f"/api/ticketing/v1/tickets/{ticket.id}")
    assert ticket_response.status_code == 200
    ticket_data = ticket_response.json()
    assert ticket_data["status"] == initial_status
    assert ticket_data["remainingJourneys"] == ticket.remaining_journeys
    assert ticket_data["activatedAt"] is None
    assert len(ticket_data["validationHistory"]) == 1
    assert ticket_data["validationHistory"][0]["result"] == "REJECTED"
    assert ticket_data["validationHistory"][0]["reason"] == expected_reason


@pytest.mark.req("FR-042")
def test_rejected_unknown_ticket_returns_reason_without_creating_ticket_or_accepted_attempt(
    validator_client: APIClient,
    active_validator: Validator,
) -> None:
    """Verify UNKNOWN_TICKET rejection returns explicit reason and creates no ticket or accepted attempt (FR-042)."""
    unknown_ticket_id = uuid.uuid4()
    initial_ticket_count = Ticket.objects.count()

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(unknown_ticket_id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 12, 5, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "REJECTED"
    assert body["reason"] == "UNKNOWN_TICKET"
    assert Ticket.objects.count() == initial_ticket_count
    assert ValidationAttempt.objects.filter(result=ValidationAttempt.Result.ACCEPTED).count() == 0


@pytest.mark.req("FR-044")
def test_multi_journey_validation_decrements_journeys_and_transitions_to_active(
    validator_client: APIClient,
    passenger: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify multi-journey validation activates ticket, decrements remaining journeys, and records state change."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)

    first_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 13, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert first_res.status_code == 200
    assert first_res.json()["result"] == "ACCEPTED"

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ACTIVE
    assert ticket.remaining_journeys == 9
    assert ticket.activated_at == datetime.fromisoformat(first_res.json()["decidedAt"])
    assert ticket.version == 2

    second_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 13, 30, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert second_res.status_code == 200
    assert second_res.json()["result"] == "ACCEPTED"

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ACTIVE
    assert ticket.remaining_journeys == 8
    assert ticket.version == 3

    changes = list(TicketStateChange.objects.filter(ticket=ticket))
    assert len(changes) == 1
    assert changes[0].from_status == Ticket.Status.ISSUED
    assert changes[0].to_status == Ticket.Status.ACTIVE
    assert changes[0].reason == TicketStateChange.Reason.VALIDATION

    ticket_data = passenger.get(f"/api/ticketing/v1/tickets/{ticket.id}").json()
    assert ticket_data["status"] == "ACTIVE"
    assert ticket_data["remainingJourneys"] == 8


@pytest.mark.req("FR-044")
def test_single_journey_validation_transitions_to_used_up_and_blocks_reuse(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
) -> None:
    """Verify single-journey validation transitions ISSUED -> USED_UP and rejects subsequent reuse (FR-044)."""
    single_type = TicketType.objects.create(
        code=f"SINGLE-FR044-{uuid.uuid4().hex[:6]}",
        name="Single Journey",
        description="One journey.",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    ticket = _create_issued_ticket(passenger_id, single_type)

    first_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 14, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert first_res.status_code == 200
    assert first_res.json()["result"] == "ACCEPTED"

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.USED_UP
    assert ticket.remaining_journeys == 0
    change = TicketStateChange.objects.get(ticket=ticket)
    assert change.from_status == Ticket.Status.ISSUED
    assert change.to_status == Ticket.Status.USED_UP
    assert change.reason == TicketStateChange.Reason.VALIDATION

    second_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 14, 5, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert second_res.status_code == 200
    assert second_res.json()["result"] == "REJECTED"
    assert second_res.json()["reason"] == "NO_JOURNEYS_LEFT"


@pytest.mark.req("FR-044")
def test_period_pass_validation_starts_validity_period(
    active_validator: Validator,
    passenger_id: uuid.UUID,
    period_ticket_type: TicketType,
) -> None:
    """Verify first validation of a period pass sets activated_at and valid_until (FR-044)."""
    ticket = _create_issued_ticket(passenger_id, period_ticket_type, status=Ticket.Status.ISSUED)
    fixed_now = datetime(2026, 12, 4, 15, 0, 0, tzinfo=UTC)

    outcome = services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id,
            validator_id=active_validator.id,
            used_at=fixed_now,
        ),
        clock=_FixedClock(fixed_now),
    )

    assert outcome.result == "ACCEPTED"
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ACTIVE
    assert ticket.remaining_journeys is None
    assert ticket.activated_at == fixed_now
    assert ticket.valid_until == fixed_now + timedelta(hours=24)


@pytest.mark.req("FR-044")
@pytest.mark.failure
def test_processing_failure_rolls_back_both_attempt_and_ticket_state(
    monkeypatch: pytest.MonkeyPatch,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Inject a failure during processing and verify attempt and ticket state roll back together (FR-044 AC-2)."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected processing failure")

    monkeypatch.setattr(services, "apply_successful_validation_state", _boom)

    with pytest.raises(RuntimeError, match="injected processing failure"):
        services.accept_validation_request(
            services.ValidationInput(
                ticket_id=ticket.id,
                validator_id=active_validator.id,
                used_at=datetime(2026, 12, 4, 16, 0, 0, tzinfo=UTC),
            )
        )

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ISSUED
    assert ticket.remaining_journeys == 10
    assert ticket.activated_at is None
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 0
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 0


@pytest.mark.req("FR-044")
@pytest.mark.failure
def test_failure_between_processing_and_response_keeps_state_and_record_consistent(
    monkeypatch: pytest.MonkeyPatch,
    validator_client: APIClient,
    passenger: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Inject a failure after processing before response delivery; state and record must agree (FR-044 AC-3)."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)

    def _fail_response(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected response delivery failure")

    monkeypatch.setattr("tickets.api.views.ValidationResponseSerializer", _fail_response)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 17, 0, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
    )
    assert response.status_code == 500

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ACTIVE
    assert ticket.remaining_journeys == 9
    assert ValidationAttempt.objects.filter(ticket=ticket, result=ValidationAttempt.Result.ACCEPTED).count() == 1
    assert TicketStateChange.objects.filter(ticket=ticket, to_status=Ticket.Status.ACTIVE).count() == 1

    ticket_data = passenger.get(f"/api/ticketing/v1/tickets/{ticket.id}").json()
    assert ticket_data["status"] == "ACTIVE"
    assert ticket_data["remainingJourneys"] == 9
    assert len(ticket_data["validationHistory"]) == 1
    assert ticket_data["validationHistory"][0]["result"] == "ACCEPTED"


@pytest.mark.req("FR-045")
def test_duplicate_validation_request_records_at_most_once_and_preserves_entitlement(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify duplicate requests with the same Idempotency-Key return the original result without double-consuming."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    idem_key = str(uuid.uuid4())
    payload = {
        "ticketId": str(ticket.id),
        "validatorId": str(active_validator.id),
        "usedAt": datetime(2026, 12, 4, 18, 0, 0, tzinfo=UTC).isoformat(),
    }

    first = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=idem_key)
    second = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=idem_key)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == first.json()
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 1

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ACTIVE
    assert ticket.remaining_journeys == 9


@pytest.mark.req("FR-045")
@pytest.mark.failure
def test_retry_after_simulated_timeout_replays_single_record_and_distinguishes_new_use(
    monkeypatch: pytest.MonkeyPatch,
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Retry after a simulated timeout yields one record/effect; a new key records a second legitimate use."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    idem_key_1 = str(uuid.uuid4())
    used_at_1 = datetime(2026, 12, 4, 18, 10, 0, tzinfo=UTC).isoformat()
    payload_1 = {"ticketId": str(ticket.id), "validatorId": str(active_validator.id), "usedAt": used_at_1}

    from tickets.api import views as ticket_views

    original_serializer = ticket_views.ValidationResponseSerializer

    def _fail_once(*args: object, **kwargs: object) -> object:
        raise RuntimeError("simulated timeout before response delivery")

    monkeypatch.setattr(ticket_views, "ValidationResponseSerializer", _fail_once)
    timed_out = validator_client.post(VALIDATIONS_URL, data=payload_1, format="json", HTTP_IDEMPOTENCY_KEY=idem_key_1)
    assert timed_out.status_code == 500

    # Restore serializer and retry the same validation with the same Idempotency-Key.
    monkeypatch.setattr(ticket_views, "ValidationResponseSerializer", original_serializer)
    retried = validator_client.post(VALIDATIONS_URL, data=payload_1, format="json", HTTP_IDEMPOTENCY_KEY=idem_key_1)
    assert retried.status_code == 200
    assert retried.json()["result"] == "ACCEPTED"
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 1

    ticket.refresh_from_db()
    assert ticket.remaining_journeys == 9

    # A different legitimate use with a new Idempotency-Key is processed as a distinct validation.
    idem_key_2 = str(uuid.uuid4())
    payload_2 = {
        "ticketId": str(ticket.id),
        "validatorId": str(active_validator.id),
        "usedAt": datetime(2026, 12, 4, 18, 20, 0, tzinfo=UTC).isoformat(),
    }
    second_use = validator_client.post(VALIDATIONS_URL, data=payload_2, format="json", HTTP_IDEMPOTENCY_KEY=idem_key_2)
    assert second_use.status_code == 200
    assert second_use.json()["attemptId"] != retried.json()["attemptId"]
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 2

    ticket.refresh_from_db()
    assert ticket.remaining_journeys == 8


@pytest.mark.req("FR-045")
def test_reused_idempotency_key_with_different_payload_returns_409(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify reusing an Idempotency-Key with a different payload returns 409 IDEMPOTENCY_KEY_REUSED."""
    ticket_a = _create_issued_ticket(passenger_id, ticket_type)
    ticket_b = _create_issued_ticket(passenger_id, ticket_type)
    idem_key = str(uuid.uuid4())
    used_at = datetime(2026, 12, 4, 18, 30, 0, tzinfo=UTC).isoformat()

    first = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": str(ticket_a.id), "validatorId": str(active_validator.id), "usedAt": used_at},
        format="json",
        HTTP_IDEMPOTENCY_KEY=idem_key,
    )
    assert first.status_code == 200

    conflict = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": str(ticket_b.id), "validatorId": str(active_validator.id), "usedAt": used_at},
        format="json",
        HTTP_IDEMPOTENCY_KEY=idem_key,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.req("NFR-013")
@pytest.mark.req("FR-045")
def test_retry_with_the_same_key_and_a_later_device_time_replays_the_first_result(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Retry with same Idempotency-Key and ticketId but later usedAt replays the first result (TV-AC-10b)."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    key = str(uuid.uuid4())
    first_time = datetime(2026, 12, 4, 18, 0, 0, tzinfo=UTC)
    payload = {
        "ticketId": str(ticket.id),
        "validatorId": str(active_validator.id),
        "usedAt": first_time.isoformat(),
    }

    first = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=key)
    retry_payload = {**payload, "usedAt": (first_time + timedelta(seconds=5)).isoformat()}
    retry = validator_client.post(VALIDATIONS_URL, data=retry_payload, format="json", HTTP_IDEMPOTENCY_KEY=key)

    assert first.status_code == 200
    assert retry.status_code == 200, retry.content
    assert retry.json() == first.json()
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 1
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 1
    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ACTIVE
    assert ticket.remaining_journeys == 9


@pytest.mark.req("FR-045")
def test_invalid_idempotency_key_header_returns_400(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify malformed Idempotency-Key header returns 400 IDEMPOTENCY_KEY_INVALID."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)

    response = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": datetime(2026, 12, 4, 18, 40, 0, tzinfo=UTC).isoformat(),
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="not-a-uuid",
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "IDEMPOTENCY_KEY_INVALID"


def _run_concurrent_validations(
    *,
    ticket_id: uuid.UUID,
    validator_id: uuid.UUID,
    worker_count: int,
    validator_token: str,
) -> list[dict[str, object]]:
    """Fire worker_count simultaneous distinct validation requests using a Barrier and return JSON responses."""
    barrier = threading.Barrier(worker_count)

    def _submit(index: int) -> dict[str, object]:
        try:
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {validator_token}")
            used_at = datetime(2026, 12, 4, 19, index, 0, tzinfo=UTC).isoformat()
            barrier.wait(timeout=5)
            response = client.post(
                VALIDATIONS_URL,
                data={
                    "ticketId": str(ticket_id),
                    "validatorId": str(validator_id),
                    "usedAt": used_at,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
            )
            assert response.status_code == 200
            return dict(response.json())
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(_submit, i) for i in range(worker_count)]
        return [future.result() for future in futures]


@pytest.mark.req("FR-046")
@pytest.mark.django_db(transaction=True)
def test_concurrent_distinct_validations_on_single_remaining_journey_allow_at_most_one(
    settings: object,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Race two distinct uses on a ticket with one remaining journey; at most one may succeed (FR-046)."""
    setattr(settings, "VALIDATOR_TOKEN", "test-validator-device-token")
    ticket = _create_issued_ticket(
        passenger_id,
        ticket_type,
        status=Ticket.Status.ACTIVE,
        remaining_journeys=1,
    )

    outcomes = _run_concurrent_validations(
        ticket_id=ticket.id,
        validator_id=active_validator.id,
        worker_count=2,
        validator_token="test-validator-device-token",
    )

    accepted = [item for item in outcomes if item["result"] == "ACCEPTED"]
    rejected = [item for item in outcomes if item["result"] == "REJECTED"]
    assert len(accepted) == 1
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "NO_JOURNEYS_LEFT"

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.USED_UP
    assert ticket.remaining_journeys == 0
    assert ValidationAttempt.objects.filter(ticket=ticket, result=ValidationAttempt.Result.ACCEPTED).count() == 1
    assert ValidationAttempt.objects.filter(ticket=ticket, result=ValidationAttempt.Result.REJECTED).count() == 1


@pytest.mark.req("FR-046")
@pytest.mark.django_db(transaction=True)
def test_concurrent_validations_cannot_exceed_multi_journey_ticket_limit(
    settings: object,
    active_validator: Validator,
    passenger_id: uuid.UUID,
) -> None:
    """Race four distinct simultaneous uses on a 2-journey ticket; exactly two succeed (FR-046)."""
    setattr(settings, "VALIDATOR_TOKEN", "test-validator-device-token")
    two_journey_type = TicketType.objects.create(
        code=f"TWO-FR046-{uuid.uuid4().hex[:6]}",
        name="Two Journeys",
        description="Two journeys on any line.",
        price_cents=280,
        currency="EUR",
        terms={"journeys": 2},
    )
    ticket = _create_issued_ticket(passenger_id, two_journey_type)

    outcomes = _run_concurrent_validations(
        ticket_id=ticket.id,
        validator_id=active_validator.id,
        worker_count=4,
        validator_token="test-validator-device-token",
    )

    accepted = [item for item in outcomes if item["result"] == "ACCEPTED"]
    rejected = [item for item in outcomes if item["result"] == "REJECTED"]
    assert len(accepted) == 2
    assert len(rejected) == 2
    assert all(item["reason"] == "NO_JOURNEYS_LEFT" for item in rejected)

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.USED_UP
    assert ticket.remaining_journeys == 0
    assert ValidationAttempt.objects.filter(ticket=ticket, result=ValidationAttempt.Result.ACCEPTED).count() == 2
    assert ValidationAttempt.objects.filter(ticket=ticket, result=ValidationAttempt.Result.REJECTED).count() == 2


@pytest.mark.req("NFR-030")
@pytest.mark.django_db(transaction=True)
def test_nfr030_concurrent_final_journey_uses_reconcile_strongly_consistent(
    settings: object,
    active_validator: Validator,
    passenger_id: uuid.UUID,
) -> None:
    """Two distinct concurrent final-journey uses cannot double-spend and reconcile cleanly (NFR-030)."""
    setattr(settings, "VALIDATOR_TOKEN", "test-validator-device-token")
    single_type = TicketType.objects.create(
        code=f"SINGLE-NFR030-{uuid.uuid4().hex[:6]}",
        name="Single Journey",
        description="One journey.",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    ticket = _create_issued_ticket(passenger_id, single_type)

    outcomes = _run_concurrent_validations(
        ticket_id=ticket.id,
        validator_id=active_validator.id,
        worker_count=2,
        validator_token="test-validator-device-token",
    )

    accepted = [item for item in outcomes if item["result"] == "ACCEPTED"]
    rejected = [item for item in outcomes if item["result"] == "REJECTED"]
    assert len(accepted) == 1
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "NO_JOURNEYS_LEFT"

    report = services.reconcile_ticket_consistency(ticket.id)
    assert report.is_consistent is True
    assert report.status == Ticket.Status.USED_UP
    assert report.remaining_journeys == 0
    assert report.accepted_validations == 1
    assert report.expected_remaining_journeys == 0


@pytest.mark.req("NFR-030")
@pytest.mark.failure
def test_nfr030_interrupted_commit_and_interrupted_response_keep_state_consistent(
    monkeypatch: pytest.MonkeyPatch,
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Interrupted commit rolls back atomically; interrupted response commits and reconciles consistently (NFR-030)."""
    ticket = _create_issued_ticket(passenger_id, ticket_type)

    # 1. Interrupted commit path: failure inside transaction rolls back both attempt and state change.
    original_create_change = TicketStateChange.objects.create

    def _fail_state_change(*args: object, **kwargs: object) -> object:
        raise RuntimeError("interrupted commit before state change")

    monkeypatch.setattr(TicketStateChange.objects, "create", _fail_state_change)
    with pytest.raises(RuntimeError, match="interrupted commit before state change"):
        services.accept_validation_request(
            services.ValidationInput(
                ticket_id=ticket.id,
                validator_id=active_validator.id,
                used_at=datetime(2026, 12, 4, 20, 0, 0, tzinfo=UTC),
                idempotency_key=uuid.uuid4(),
            )
        )

    monkeypatch.setattr(TicketStateChange.objects, "create", original_create_change)
    report_after_rollback = services.reconcile_ticket_consistency(ticket.id)
    assert report_after_rollback.is_consistent is True
    assert report_after_rollback.status == Ticket.Status.ISSUED
    assert report_after_rollback.remaining_journeys == 10
    assert report_after_rollback.accepted_validations == 0

    # 2. Interrupted response path: failure after commit leaves state and record consistent; retry replays safely.
    from tickets.api import views as ticket_views

    original_serializer = ticket_views.ValidationResponseSerializer

    def _fail_response(*args: object, **kwargs: object) -> object:
        raise RuntimeError("interrupted response delivery")

    monkeypatch.setattr(ticket_views, "ValidationResponseSerializer", _fail_response)
    idem_key = str(uuid.uuid4())
    payload = {
        "ticketId": str(ticket.id),
        "validatorId": str(active_validator.id),
        "usedAt": datetime(2026, 12, 4, 20, 5, 0, tzinfo=UTC).isoformat(),
    }
    interrupted = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=idem_key)
    assert interrupted.status_code == 500

    report_after_response_failure = services.reconcile_ticket_consistency(ticket.id)
    assert report_after_response_failure.is_consistent is True
    assert report_after_response_failure.status == Ticket.Status.ACTIVE
    assert report_after_response_failure.remaining_journeys == 9
    assert report_after_response_failure.accepted_validations == 1

    monkeypatch.setattr(ticket_views, "ValidationResponseSerializer", original_serializer)
    retried = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=idem_key)
    assert retried.status_code == 200
    assert retried.json()["result"] == "ACCEPTED"

    report_after_retry = services.reconcile_ticket_consistency(ticket.id)
    assert report_after_retry.is_consistent is True
    assert report_after_retry.remaining_journeys == 9
    assert report_after_retry.accepted_validations == 1
