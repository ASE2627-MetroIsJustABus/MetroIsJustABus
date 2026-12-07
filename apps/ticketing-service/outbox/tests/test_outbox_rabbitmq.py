"""Integration test of the ticketing outbox relay against a real RabbitMQ broker (FR-036, NFR-015).

Marked `integration` like the other ticketing PostgreSQL tests. The CI job `test-ticketing` runs
`-m "not system"` and has no broker, so the test skips itself (with the reason shown in `pytest -rs`)
when nothing accepts connections at RABBITMQ_HOST:RABBITMQ_PORT.
"""

import json
import socket
import time
import uuid
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Any  # Any: pika channel, method frame and properties
from unittest.mock import Mock

import pika
import pytest
from django.conf import settings
from django.core.management import call_command
from jsonschema import Draft202012Validator, FormatChecker
from metro_common.events import TicketPurchasedV1

from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE
from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from purchases.models import Purchase
from purchases.services import PurchaseRequest, create_purchase
from ticket_types.models import TicketType

pytestmark = [pytest.mark.integration, pytest.mark.django_db(transaction=True)]

EVENT_SCHEMA = Path(__file__).resolve().parents[4] / "contracts/events/ticket-purchased.v1.schema.json"
CORRELATION_ID = "ticketing-relay-integration"


def _broker_reachable() -> bool:
    try:
        with socket.create_connection((settings.RABBITMQ_HOST, settings.RABBITMQ_PORT), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture
def purchased_queue() -> Iterator[tuple[Any, str]]:
    """Exclusive queue bound to ticketing.ticket.purchased on metro.events, declared before publishing."""
    if not _broker_reachable():
        pytest.skip(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}")
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=settings.RABBITMQ_PORT,
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
        )
    )
    channel = connection.channel()
    channel.exchange_declare(exchange=DEFAULT_EXCHANGE, exchange_type="topic", durable=True)
    queue = channel.queue_declare(queue="", exclusive=True, auto_delete=True).method.queue
    channel.queue_bind(queue=queue, exchange=DEFAULT_EXCHANGE, routing_key=TicketPurchasedV1.ROUTING_KEY)
    try:
        yield channel, queue
    finally:
        connection.close()


def _get_message(channel: Any, queue: str, *, timeout: float) -> tuple[Any, Any, bytes] | None:
    """Poll the queue until a message arrives or the timeout passes (tests never sleep blindly)."""
    deadline = time.monotonic() + timeout
    while True:
        method, properties, body = channel.basic_get(queue=queue, auto_ack=True)
        if method is not None:
            return method, properties, body
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)


def _approved_payment_client() -> PaymentClient:
    client = Mock(spec=PaymentClient)
    client.pay.return_value = PaymentResult(PaymentOutcome.APPROVED, payment_id=str(uuid.uuid4()))
    return client


def _run_relay_once() -> str:
    out = StringIO()
    call_command("publish_outbox", "--once", stdout=out)
    return out.getvalue()


@pytest.mark.req("FR-036", "NFR-015")
def test_completed_purchase_event_is_published_once_and_matches_the_contract(
    purchased_queue: tuple[Any, str],
) -> None:
    channel, queue = purchased_queue
    ticket_type = TicketType.objects.create(
        code="SINGLE",
        name="Single journey",
        description="One journey on any line.",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    payment = _approved_payment_client()
    outcome = create_purchase(
        PurchaseRequest(
            passenger_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=ticket_type.id,
            expected_price_cents=150,
            payment_method_token="sim_approve",
        ),
        payment_client=payment,
        correlation_id=CORRELATION_ID,
    )
    assert outcome.http_status == 201
    purchase = Purchase.objects.get(id=outcome.purchase_id)
    row = OutboxEvent.objects.get()
    assert row.status == OutboxEvent.Status.PENDING

    assert "published=1, failed=0" in _run_relay_once()

    received = _get_message(channel, queue, timeout=5)
    assert received is not None, "TicketPurchased did not arrive on the bound queue"
    method, properties, body = received
    assert method.routing_key == "ticketing.ticket.purchased"
    assert properties.message_id == str(row.event_id)
    assert properties.correlation_id == CORRELATION_ID
    assert properties.delivery_mode == 2
    message = json.loads(body)
    Draft202012Validator(
        json.loads(EVENT_SCHEMA.read_text(encoding="utf-8")),
        format_checker=FormatChecker(),
    ).validate(message)
    assert (message["type"], message["version"]) == ("TicketPurchased", 1)
    assert message["eventId"] == str(row.event_id)
    assert message["payload"]["purchaseId"] == str(purchase.id)
    row.refresh_from_db()
    assert (row.status, row.attempts) == (OutboxEvent.Status.PUBLISHED, 1)

    assert "published=0, failed=0" in _run_relay_once()
    assert _get_message(channel, queue, timeout=1) is None
    row.refresh_from_db()
    assert (row.status, row.attempts) == (OutboxEvent.Status.PUBLISHED, 1)
