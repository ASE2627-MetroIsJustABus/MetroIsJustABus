"""Real ticketing relay -> RabbitMQ -> notification consumer, in isolated service processes."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any  # Any: JSON event body and AMQP message properties

import pika
import pytest
from django.conf import settings
from django.db import connection
from jsonschema import Draft202012Validator, FormatChecker

from inbox.models import InboxEvent, InboxNotification
from notifications.events.consumer import NotificationEventConsumer
from notifications.models import NotificationRecord

pytestmark = [pytest.mark.integration, pytest.mark.django_db(transaction=True), pytest.mark.req("FR-036", "NFR-015")]
ROOT = Path(__file__).resolve().parents[4]

# A separate Django process keeps both services' common/config/apps modules and
# databases isolated. Only the AMQP event crosses the service boundary.
PRODUCE = """
import json, sys, uuid
from unittest.mock import Mock
sys.path.insert(0, sys.argv[1])
import django
django.setup()
from django.db import connection
from django.test.utils import setup_databases, teardown_databases
from outbox.models import OutboxEvent
from outbox.publisher import OutboxPublisher
from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from purchases.services import PurchaseRequest, create_purchase
from ticket_types.models import TicketType
db = setup_databases(verbosity=0, interactive=False)
publisher = OutboxPublisher()
try:
    ticket_type = TicketType.objects.create(code='SINGLE', name='Single', description='Single journey',
        price_cents=150, currency='EUR', terms={'journeys': 1})
    payment = Mock(spec=PaymentClient)
    payment.pay.return_value = PaymentResult(PaymentOutcome.APPROVED, payment_id=str(uuid.uuid4()))
    result = create_purchase(PurchaseRequest(passenger_id=uuid.uuid4(), idempotency_key=uuid.uuid4(),
        ticket_type_id=ticket_type.id, expected_price_cents=150, payment_method_token='sim_approve'),
        payment_client=payment, correlation_id='met30-real-purchase')
    assert result.http_status == 201
    assert not connection.in_atomic_block
    # Verify visibility through a separate connection before running the relay.
    proof = connection.copy(alias='proof')
    try:
        with proof.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM outbox_event')
            assert cursor.fetchone()[0] == 1
    finally:
        proof.close()
    event = OutboxEvent.objects.get()
    first = publisher.publish_pending()
    second = publisher.publish_pending()
    assert (first.published, first.failed, second.published, second.failed) == (1, 0, 0, 0)
    print('MET30_EVENT=' + json.dumps(event.body))
finally:
    publisher.close()
    teardown_databases(db, verbosity=0)
"""


def _drain_one(consumer: NotificationEventConsumer) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if consumer.consume_batch(max_messages=1):
            return
        time.sleep(0.05)
    pytest.fail("Purchase event did not reach the notification consumer")


def test_committed_purchase_relay_consumer_and_redelivery() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("Cross-service committed-purchase test requires PostgreSQL")
    try:
        with socket.create_connection((settings.RABBITMQ_HOST, settings.RABBITMQ_PORT), timeout=1):
            pass
    except OSError:
        pytest.skip("RabbitMQ is unavailable; this is not passing integration evidence")

    name = f"met30.purchase.{uuid.uuid4().hex}"
    consumer = NotificationEventConsumer(queue=name, dlx=f"{name}.dlx", dlq=f"{name}.dlq", raise_on_error=True)
    try:
        consumer.setup_topology()
        child_env = dict(os.environ)
        child_env["DJANGO_SETTINGS_MODULE"] = "config.settings"
        # The child creates/destroys its own ticketing test database, never the
        # notification database. Connection credentials are inherited, never printed.
        child_env["POSTGRES_DB"] = f"met30_ticketing_{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory(prefix="met30-producer-") as cwd:
            produced = subprocess.run(
                [sys.executable, "-c", PRODUCE, str(ROOT / "apps/ticketing-service")],
                cwd=cwd,
                env=child_env,
                capture_output=True,
                text=True,
                timeout=60,
                check=True,
            )
        line = next(line for line in produced.stdout.splitlines() if line.startswith("MET30_EVENT="))
        event: dict[str, Any] = json.loads(line.removeprefix("MET30_EVENT="))
        Draft202012Validator(
            json.loads((ROOT / "contracts/events/ticket-purchased.v1.schema.json").read_text(encoding="utf-8")),
            format_checker=FormatChecker(),
        ).validate(event)

        _drain_one(consumer)
        notification = InboxNotification.objects.get()
        assert str(notification.passenger_id) == event["payload"]["passengerId"]
        assert str(notification.event_id) == event["eventId"]
        assert event["payload"]["ticketId"] in notification.body
        inbox = InboxEvent.objects.get()
        assert inbox.correlation_id == event["correlationId"]
        assert inbox.payload == event["payload"]
        assert NotificationRecord.objects.count() == 1

        consumer.channel.confirm_delivery()
        consumer.channel.basic_publish(
            exchange=consumer.exchange,
            routing_key="ticketing.ticket.purchased",
            body=json.dumps(event).encode(),
            properties=pika.BasicProperties(
                delivery_mode=2, message_id=event["eventId"], correlation_id=event["correlationId"]
            ),
            mandatory=True,
        )
        _drain_one(consumer)
        assert (
            InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 1
        )
        assert consumer.consume_batch(max_messages=1) == 0
    finally:
        if consumer.channel is not None and consumer.channel.is_open:
            consumer.channel.queue_delete(queue=name)
            consumer.channel.queue_delete(queue=f"{name}.dlq")
            consumer.channel.exchange_delete(exchange=f"{name}.dlx")
        consumer.stop()
