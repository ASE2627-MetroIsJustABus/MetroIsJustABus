import uuid
from datetime import UTC, datetime

import pytest
from rest_framework.test import APIClient

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket, ValidationAttempt, Validator

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

VALIDATIONS_URL = "/api/ticketing/v1/validations"


def _create_issued_ticket(passenger_id: uuid.UUID, ticket_type: TicketType) -> Ticket:
    """Create a minimal issued ticket for validation intake tests."""
    now = datetime.now(UTC)
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint="validation-test-fp",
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
        correlation_id="test-corr",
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
