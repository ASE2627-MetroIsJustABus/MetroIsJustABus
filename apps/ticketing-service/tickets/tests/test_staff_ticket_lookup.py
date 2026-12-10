"""FR-084: staff look up a ticket and its validation history for support (MET-69).

GET /api/ticketing/v1/staff/tickets/{ticketId} and .../validations. Staff only (FR-101); no personal data beyond UUIDs
(FR-102, NFR-056); journeys and validity come from the validation evaluator (tickets/validity.py).
"""

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from common.clock import Clock
from ticket_types.models import TicketType
from tickets import services
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator
from tickets.tests.test_validation_api import _create_issued_ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-084")]

URL = "/api/ticketing/v1/staff/tickets"
T0 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=UTC)


class _FixedClock(Clock):
    def __init__(self, fixed_now: datetime) -> None:
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        return self._fixed_now


@pytest.fixture
def staff(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> APIClient:
    return api_client_for(uuid.uuid4(), "staff")


@pytest.fixture
def expiring_type() -> TicketType:
    return TicketType.objects.create(
        code="TRIPLE_1H",
        name="Three journeys, one hour",
        description="Three journeys until one hour after T0.",
        price_cents=400,
        currency="EUR",
        terms={"journeys": 3, "expires_at": (T0 + timedelta(hours=1)).isoformat()},
    )


def _validate(ticket: Ticket, validator: Validator, at: datetime) -> None:
    services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id, validator_id=validator.id, used_at=at, idempotency_key=uuid.uuid4()
        ),
        clock=_FixedClock(at),
    )


@pytest.fixture
def used_ticket(passenger_id: uuid.UUID, expiring_type: TicketType, active_validator: Validator) -> Ticket:
    """Two accepted uses, then two rejected (EXPIRED at the absolute expiry and one second later)."""
    ticket = _create_issued_ticket(passenger_id, expiring_type)
    for at in (T0, T0 + timedelta(minutes=10), T0 + timedelta(hours=1), T0 + timedelta(hours=1, seconds=1)):
        _validate(ticket, active_validator, at)
    ticket.refresh_from_db()
    return ticket


def test_staff_gets_ticket_state_journeys_validity_and_state_changes(
    staff: APIClient, used_ticket: Ticket, passenger_id: uuid.UUID, expiring_type: TicketType
) -> None:
    response = staff.get(f"{URL}/{used_ticket.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(used_ticket.id)
    assert body["passengerId"] == str(passenger_id)
    assert body["purchaseId"] == str(used_ticket.purchase_id)
    assert body["ticketType"] == {"id": str(expiring_type.id), "code": "TRIPLE_1H", "name": "Three journeys, one hour"}
    assert body["status"] == used_ticket.status == Ticket.Status.ACTIVE
    assert body["terms"] == used_ticket.terms_snapshot
    assert body["journeys"] == {"permitted": 3, "used": 2, "remaining": 1}
    assert body["validity"] == {
        "firstUseAt": T0.isoformat().replace("+00:00", "Z"),
        "periodEndsAt": None,  # no period_minutes in these terms: only the absolute expiry applies
        "absoluteExpiry": (T0 + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
        "expiredNow": True,
    }
    assert body["validations"] == {"total": 4, "accepted": 2, "rejected": 2}
    changes = list(TicketStateChange.objects.filter(ticket=used_ticket).order_by("created_at"))
    assert [(c["fromStatus"], c["toStatus"], c["reason"]) for c in body["stateChanges"]] == [
        (c.from_status, c.to_status, c.reason) for c in changes
    ]
    assert {"issuedAt", "updatedAt"} <= body.keys()


def test_period_end_is_computed_from_the_first_use(
    staff: APIClient, passenger_id: uuid.UUID, period_ticket_type: TicketType, active_validator: Validator
) -> None:
    ticket = _create_issued_ticket(passenger_id, period_ticket_type)  # terms {"period_minutes": 1440}
    _validate(ticket, active_validator, T0)

    body = staff.get(f"{URL}/{ticket.id}").json()

    assert body["journeys"] == {"permitted": None, "used": 1, "remaining": None}
    assert body["validity"]["firstUseAt"] == T0.isoformat().replace("+00:00", "Z")
    assert body["validity"]["periodEndsAt"] == (T0 + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    assert body["validity"]["absoluteExpiry"] is None


def test_staff_gets_validation_history_newest_first_matching_the_database(
    staff: APIClient, used_ticket: Ticket
) -> None:
    response = staff.get(f"{URL}/{used_ticket.id}/validations")

    assert response.status_code == 200
    results = response.json()["results"]
    expected = list(ValidationAttempt.objects.filter(ticket=used_ticket).order_by("-decided_at", "-id"))
    assert [r["attemptId"] for r in results] == [str(a.id) for a in expected]
    assert [(r["result"], r["reason"]) for r in results] == [
        ("REJECTED", "EXPIRED"),
        ("REJECTED", "EXPIRED"),
        ("ACCEPTED", None),
        ("ACCEPTED", None),
    ]
    assert all(r["validatorId"] == str(expected[0].validator_id) for r in results)
    assert all(r["stopId"] == str(expected[0].stop_id) for r in results)
    assert results[0]["decidedAt"] == (T0 + timedelta(hours=1, seconds=1)).isoformat().replace("+00:00", "Z")


def test_validation_history_is_paginated(staff: APIClient, used_ticket: Ticket) -> None:
    first = staff.get(f"{URL}/{used_ticket.id}/validations", {"limit": 3}).json()
    assert len(first["results"]) == 3
    assert first["next"]
    second = staff.get(first["next"]).json()
    ids = [r["attemptId"] for r in first["results"] + second["results"]]
    assert len(ids) == len(set(ids)) == 4


@pytest.mark.parametrize("suffix", ["", "/validations"])
def test_visitor_gets_401_and_passenger_gets_403_even_for_their_own_ticket(
    passenger: APIClient, used_ticket: Ticket, suffix: str
) -> None:
    visitor = APIClient().get(f"{URL}/{used_ticket.id}{suffix}")
    assert visitor.status_code == 401
    assert visitor.json()["error"]["code"]

    own = passenger.get(f"{URL}/{used_ticket.id}{suffix}")
    assert own.status_code == 403
    assert own.json()["error"]["code"]


@pytest.mark.parametrize("suffix", ["", "/validations"])
def test_unknown_ticket_is_404_in_the_error_shape(staff: APIClient, suffix: str) -> None:
    response = staff.get(f"{URL}/{uuid.uuid4()}{suffix}")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "TICKET_NOT_FOUND"
    assert error["correlationId"]


def test_response_holds_no_personal_data(staff: APIClient, used_ticket: Ticket) -> None:
    text = (
        staff.get(f"{URL}/{used_ticket.id}").content.decode()
        + staff.get(f"{URL}/{used_ticket.id}/validations").content.decode()
    )
    assert "@" not in text
    for key in ("email", "fullName", "full_name", "phone", "paymentMethodToken", "payment_method_token"):
        assert f'"{key}"' not in text
    assert json.loads(staff.get(f"{URL}/{used_ticket.id}").content)["passengerId"] == str(used_ticket.passenger_id)


def test_query_count_does_not_grow_with_history(
    staff: APIClient, passenger_id: uuid.UUID, expiring_type: TicketType, active_validator: Validator
) -> None:
    def queries(ticket: Ticket, suffix: str) -> int:
        with CaptureQueriesContext(connection) as captured:
            assert staff.get(f"{URL}/{ticket.id}{suffix}").status_code == 200
        return len(captured.captured_queries)

    small = _create_issued_ticket(passenger_id, expiring_type)
    _validate(small, active_validator, T0)
    large = _create_issued_ticket(passenger_id, expiring_type)
    for minute in range(25):
        ValidationAttempt.objects.create(
            validator=active_validator,
            stop_id=active_validator.stop_id,
            presented_ticket_id=large.id,
            ticket=large,
            result=ValidationAttempt.Result.REJECTED,
            reason=ValidationAttempt.Reason.INVALID_CONTEXT,
            decided_at=T0 + timedelta(minutes=minute),
        )

    for suffix in ("", "/validations"):
        assert queries(small, suffix) == queries(large, suffix)
    assert queries(large, "") <= 6
    assert queries(large, "/validations") <= 3
