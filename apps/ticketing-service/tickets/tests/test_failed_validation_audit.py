"""Tests for FR-047 failed validation audit recording, filtering, and entitlement isolation (MET-39)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.test import APIClient

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets import selectors, services
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-047")]

VALIDATIONS_URL = "/api/ticketing/v1/validations"


def _create_ticket(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    *,
    status: str = Ticket.Status.ISSUED,
    remaining_journeys: int | None = None,
    terms_snapshot: dict[str, object] | None = None,
) -> Ticket:
    """Create a ticket fixture for failed-validation audit tests."""
    now = datetime.now(UTC)
    snapshot = ticket_type.terms if terms_snapshot is None else terms_snapshot
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint=f"audit-{uuid.uuid4().hex[:8]}",
        ticket_type=ticket_type,
        terms_snapshot=snapshot,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_audit",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="audit-corr",
    )
    return Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=snapshot,
        price_cents=purchase.price_cents,
        currency=purchase.currency,
        status=status,
        issued_at=now,
        remaining_journeys=remaining_journeys,
    )


def test_rejected_attempts_record_audit_context_and_filter_by_scope(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Verify rejected validations store full audit context and support reason, stop, and period filters."""
    other_stop = uuid.uuid4()
    second_validator = Validator.objects.create(
        stop_id=other_stop,
        status=Validator.Status.ACTIVE,
        code=f"VAL-AUDIT-{uuid.uuid4().hex[:6]}",
    )
    cancelled = _create_ticket(passenger_id, ticket_type, status=Ticket.Status.CANCELLED)
    expired = _create_ticket(
        passenger_id,
        ticket_type,
        terms_snapshot={"journeys": 5, "expires_at": "2020-01-01T00:00:00Z"},
    )
    unknown_ticket_id = uuid.uuid4()

    t_cancel = datetime(2026, 12, 4, 10, 0, 0, tzinfo=UTC)
    t_expire = datetime(2026, 12, 4, 11, 0, 0, tzinfo=UTC)
    t_unknown = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)

    res_cancel = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": str(cancelled.id), "validatorId": str(active_validator.id), "usedAt": t_cancel.isoformat()},
        format="json",
    )
    res_expire = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": str(expired.id), "validatorId": str(second_validator.id), "usedAt": t_expire.isoformat()},
        format="json",
    )
    res_unknown = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(unknown_ticket_id),
            "validatorId": str(second_validator.id),
            "usedAt": t_unknown.isoformat(),
        },
        format="json",
    )

    assert res_cancel.status_code == 200
    assert res_expire.status_code == 200
    assert res_unknown.status_code == 200

    all_entries = services.list_failed_validation_audit_entries()
    assert len(all_entries) == 3

    cancelled_entries = services.list_failed_validation_audit_entries(reason=ValidationAttempt.Reason.CANCELLED)
    assert len(cancelled_entries) == 1
    entry = cancelled_entries[0]
    assert entry.attempt_id == uuid.UUID(res_cancel.json()["attemptId"])
    assert entry.ticket_id == cancelled.id
    assert entry.presented_ticket_id == cancelled.id
    assert entry.ticket_status == Ticket.Status.CANCELLED
    assert entry.remaining_journeys == 10
    assert entry.validator_id == active_validator.id
    assert entry.validator_code == active_validator.code
    assert entry.stop_id == active_validator.stop_id
    assert entry.reason == ValidationAttempt.Reason.CANCELLED
    assert entry.used_at == t_cancel

    unknown_entries = services.list_failed_validation_audit_entries(
        stop_id=other_stop,
        ticket_id=unknown_ticket_id,
    )
    assert len(unknown_entries) == 1
    assert unknown_entries[0].ticket_id is None
    assert unknown_entries[0].presented_ticket_id == unknown_ticket_id
    assert unknown_entries[0].validator_code == second_validator.code
    assert unknown_entries[0].reason == ValidationAttempt.Reason.UNKNOWN_TICKET


def test_failed_attempts_remain_distinguishable_from_accepted_and_preserve_entitlement(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
) -> None:
    """Confirm failed attempts never mix with accepted validations and never consume ticket entitlements."""
    valid_ticket = _create_ticket(passenger_id, ticket_type)
    context_blocked_ticket = _create_ticket(
        passenger_id,
        ticket_type,
        terms_snapshot={"journeys": 4, "allowed_stop_ids": [str(uuid.uuid4())]},
    )
    now = datetime.now(UTC)

    # 1. Successful validation on valid_ticket (10 -> 9).
    ok_res = validator_client.post(
        VALIDATIONS_URL,
        data={"ticketId": str(valid_ticket.id), "validatorId": str(active_validator.id), "usedAt": now.isoformat()},
        format="json",
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["result"] == "ACCEPTED"

    # 2. Failed validation on context_blocked_ticket (4 journeys must remain untouched).
    fail_res = validator_client.post(
        VALIDATIONS_URL,
        data={
            "ticketId": str(context_blocked_ticket.id),
            "validatorId": str(active_validator.id),
            "usedAt": (now + timedelta(minutes=1)).isoformat(),
        },
        format="json",
    )
    assert fail_res.status_code == 200
    assert fail_res.json()["result"] == "REJECTED"
    assert fail_res.json()["reason"] == "INVALID_CONTEXT"

    # Entitlement of rejected ticket is untouched.
    context_blocked_ticket.refresh_from_db()
    assert context_blocked_ticket.status == Ticket.Status.ISSUED
    assert context_blocked_ticket.remaining_journeys == 4
    assert context_blocked_ticket.activated_at is None
    assert TicketStateChange.objects.filter(ticket=context_blocked_ticket).count() == 0

    # Audit queries return only failed attempts; accepted queries return only accepted attempts.
    failed_entries = services.list_failed_validation_audit_entries()
    assert [e.attempt_id for e in failed_entries] == [uuid.UUID(fail_res.json()["attemptId"])]
    assert services.summarize_failed_validations() == {"INVALID_CONTEXT": 1}
    assert selectors.get_successful_validation(uuid.UUID(fail_res.json()["attemptId"])) is None
    assert list(selectors.list_successful_validations(context_blocked_ticket)) == []
    assert [a.id for a in selectors.list_successful_validations(valid_ticket)] == [
        uuid.UUID(ok_res.json()["attemptId"]),
    ]
