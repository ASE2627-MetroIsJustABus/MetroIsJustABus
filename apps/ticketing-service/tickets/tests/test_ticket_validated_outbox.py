import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from outbox.models import OutboxEvent
from outbox.publisher import OutboxPublisher
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets import services
from tickets.models import Ticket, Validator

pytestmark = [pytest.mark.django_db]

SCHEMA_PATH = Path(__file__).resolve().parents[4] / "contracts/events/ticket-validated.v1.schema.json"


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _create_ticket(passenger_id: uuid.UUID, ticket_type: TicketType, *, status: str = Ticket.Status.ISSUED) -> Ticket:
    now = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint="fp-validated-event",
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
        status=status,
        issued_at=now,
    )


@pytest.mark.req("FR-051")
@pytest.mark.req("NFR-015")
@pytest.mark.contract
def test_accepted_validation_enqueues_anonymized_ticket_validated_event_and_declares_binding() -> None:
    decided_at = datetime(2026, 12, 7, 9, 15, tzinfo=UTC)
    stop_id = uuid.uuid4()
    validator = Validator.objects.create(stop_id=stop_id, code="VAL-OUTBOX-1")
    ticket_type = TicketType.objects.create(
        code="SINGLE_OUTBOX",
        name="Single",
        description="One journey",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    ticket = _create_ticket(uuid.uuid4(), ticket_type)

    outcome = services.accept_validation_request(
        services.ValidationInput(
            ticket_id=ticket.id,
            validator_id=validator.id,
            used_at=decided_at,
            idempotency_key=uuid.uuid4(),
        ),
        clock=_FixedClock(decided_at),
    )

    assert outcome.result == "ACCEPTED"
    event = OutboxEvent.objects.get(event_type="TicketValidated")
    assert event.routing_key == "ticketing.ticket.validated"
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(event.body)

    payload = event.body["payload"]
    assert payload["validationId"] == str(outcome.attempt_id)
    assert payload["validatorId"] == str(validator.id)
    assert payload["stopId"] == str(stop_id)
    assert "ticketId" not in payload
    assert "passengerId" not in payload

    # Verify OutboxPublisher declares occupancy-service.events binding before publishing when queue APIs exist.
    class _BindingTrackingChannel:
        def __init__(self) -> None:
            self.is_closed = False
            self.bindings: list[tuple[str, str, str]] = []

        def exchange_declare(self, **_: object) -> None:
            pass

        def queue_declare(self, **_: object) -> None:
            pass

        def queue_bind(self, *, queue: str, exchange: str, routing_key: str) -> None:
            self.bindings.append((queue, exchange, routing_key))

        def queue_unbind(self, **_: object) -> None:
            pass

        def confirm_delivery(self) -> None:
            pass

        def add_on_return_callback(self, _cb: object) -> None:
            pass

    tracking_channel = _BindingTrackingChannel()
    OutboxPublisher(channel=tracking_channel).setup_topology()
    assert ("occupancy-service.events", "metro.events", "ticketing.ticket.validated") in tracking_channel.bindings
    assert ("occupancy-service.events.dlq", "metro.events.dlx", "occupancy-service.events.dlq") in (
        tracking_channel.bindings
    )


@pytest.mark.req("FR-051")
def test_rejected_validation_emits_no_ticket_validated_event() -> None:
    decided_at = datetime(2026, 12, 7, 9, 15, tzinfo=UTC)
    validator = Validator.objects.create(stop_id=uuid.uuid4(), code="VAL-OUTBOX-2")

    outcome = services.accept_validation_request(
        services.ValidationInput(
            ticket_id=uuid.uuid4(),
            validator_id=validator.id,
            used_at=decided_at,
            idempotency_key=uuid.uuid4(),
        ),
        clock=_FixedClock(decided_at),
    )

    assert outcome.result == "REJECTED"
    assert OutboxEvent.objects.filter(event_type="TicketValidated").count() == 0
