"""NFR-015: an entrance validation interrupted before its local commit leaves no partial effect (MET-94).

The validation attempt, the journey decrement, the ticket state change and the TicketValidated outbox row are written
in one transaction (tickets/services.py, process_validation_transaction). If the outbox write fails, none of them may
remain, and the same request can be retried with one effect.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from rest_framework.test import APIClient

from outbox.models import OutboxEvent
from ticket_types.models import TicketType
from tickets import services
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator
from tickets.tests.test_validation_api import VALIDATIONS_URL, _create_issued_ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("NFR-015", "FR-044")]


def test_failed_outbox_write_rolls_back_the_validation_and_the_retry_applies_once(
    validator_client: APIClient,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = _create_issued_ticket(passenger_id, ticket_type)
    key = str(uuid.uuid4())
    payload = {
        "ticketId": str(ticket.id),
        "validatorId": str(active_validator.id),
        "usedAt": datetime(2026, 12, 4, 21, 0, 0, tzinfo=UTC).isoformat(),
    }

    with monkeypatch.context() as patch:
        patch.setattr(services, "enqueue", Mock(side_effect=RuntimeError("outbox write failed")))
        failed = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=key)

    # The NFR-063 handler answers 500 with the error shape; the validator retries with the same key.
    assert failed.status_code == 500
    assert failed.json()["error"]["code"] == "INTERNAL_ERROR"

    ticket.refresh_from_db()
    assert ticket.status == Ticket.Status.ISSUED
    assert ticket.remaining_journeys == 10
    assert not ValidationAttempt.objects.exists()
    assert not TicketStateChange.objects.filter(ticket=ticket).exists()
    assert not OutboxEvent.objects.exists()

    retry = validator_client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=key)

    assert retry.status_code == 200
    assert retry.json()["result"] == "ACCEPTED"
    ticket.refresh_from_db()
    assert ticket.remaining_journeys == 9
    assert ValidationAttempt.objects.filter(ticket=ticket).count() == 1
    assert TicketStateChange.objects.filter(ticket=ticket).count() == 1
    assert OutboxEvent.objects.filter(event_type="TicketValidated").count() == 1
