"""NFR-013 retry-safety cells for entrance validation that had no test (MET-92)."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from django.db import connection, connections
from rest_framework.test import APIClient

from outbox.models import OutboxEvent
from ticket_types.models import TicketType
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator
from tickets.tests.test_validation_api import VALIDATIONS_URL, _create_issued_ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("NFR-013")]

DEVICE_TOKEN = "test-validator-device-token"


@pytest.mark.req("FR-045")
@pytest.mark.parametrize("known_ticket", [True, False], ids=["known-ticket", "unknown-ticket"])
@pytest.mark.django_db(transaction=True)
def test_parallel_requests_with_the_same_key_record_one_attempt_and_consume_one_journey(
    settings: object,
    active_validator: Validator,
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    known_ticket: bool,
) -> None:
    """TV-V03: the same request sent in parallel with one key gives one record, one result and at most one journey."""
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent same-key validation requires PostgreSQL")
    setattr(settings, "VALIDATOR_TOKEN", DEVICE_TOKEN)
    ticket = _create_issued_ticket(passenger_id, ticket_type) if known_ticket else None
    ticket_id = ticket.id if ticket is not None else uuid.uuid4()
    key = str(uuid.uuid4())
    # Covers parallel identical usedAt payloads; TV-AC-10b (same key + ticketId with a later usedAt -> 409)
    # is tracked in MET-195 (PR #80) because this branch maps existing behaviour without changing service code.
    payload = {
        "ticketId": str(ticket_id),
        "validatorId": str(active_validator.id),
        "usedAt": datetime(2026, 12, 4, 20, 0, 0, tzinfo=UTC).isoformat(),
    }
    worker_count = 6
    barrier = threading.Barrier(worker_count)

    def submit() -> tuple[int, dict[str, object]]:
        try:
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {DEVICE_TOKEN}")
            barrier.wait(timeout=10)
            response = client.post(VALIDATIONS_URL, data=payload, format="json", HTTP_IDEMPOTENCY_KEY=key)
            return response.status_code, dict(response.json())
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        results = list(executor.map(lambda _: submit(), range(worker_count)))

    assert {status for status, _ in results} == {200}
    assert len({body["attemptId"] for _, body in results}) == 1
    assert ValidationAttempt.objects.filter(validator=active_validator, idempotency_key=key).count() == 1
    if ticket is not None:
        ticket.refresh_from_db()
        assert ticket.remaining_journeys == 9
        assert TicketStateChange.objects.filter(ticket=ticket).count() == 1
        assert OutboxEvent.objects.filter(event_type="TicketValidated").count() == 1
    else:
        assert not Ticket.objects.filter(id=ticket_id).exists()
        assert not OutboxEvent.objects.filter(event_type="TicketValidated").exists()
