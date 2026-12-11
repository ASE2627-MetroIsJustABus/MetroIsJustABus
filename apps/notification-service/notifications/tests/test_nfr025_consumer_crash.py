"""NFR-025 / NFR-085 / NFR-015: a notification consumer crashes mid-processing on a real broker and database.

The consumer process "dies" by dropping its AMQP connection without acknowledging, exactly what a killed container
does. RabbitMQ then requeues the unacknowledged message and redelivers it to the restarted consumer.

- FR-CRASH-1: crash before the local commit. Nothing was committed; the redelivery is processed normally.
- FR-CRASH-2: crash after the local commit, before the ack. The redelivery is recognised by the inbox and only acked.

Both end with exactly one inbox event, one in-app notification and one delivery record, and an empty queue.
Needs RabbitMQ and PostgreSQL (scripts/test/run-failure-recovery.sh --all). Without a broker it skips with the reason,
like the other broker tests; the runner and the NFR-081 integration gates count a skip as a failure.
"""

import json
import socket
import time
import uuid
from collections.abc import Iterator
from typing import Any  # Any: pika connection, channel, method frame and properties
from unittest.mock import patch

import pika
import pytest
from django.conf import settings
from metro_common.events import TicketPurchasedV1

from inbox.models import InboxEvent, InboxNotification
from notifications.events.consumer import NotificationEventConsumer
from notifications.events.handler import handle_event_message
from notifications.models import NotificationRecord
from notifications.tests.test_ticket_purchased import purchase_event

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db(transaction=True),
    pytest.mark.req("NFR-025", "NFR-085", "NFR-015", "NFR-013"),
]


def _connect() -> Any:
    try:
        with socket.create_connection((settings.RABBITMQ_HOST, settings.RABBITMQ_PORT), timeout=2):
            pass
    except OSError as exc:  # shown by `pytest -rs`; the integration gates and the runner fail on any skip
        pytest.skip(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}: {exc}")
    return pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=settings.RABBITMQ_PORT,
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
        )
    )


@pytest.fixture
def queue() -> Iterator[str]:
    """A durable queue of its own, so another connection can see what a dead one left unacknowledged."""
    name = f"nfr025-crash-{uuid.uuid4()}"
    connection = _connect()
    connection.channel().queue_declare(queue=name, durable=True)
    connection.close()
    yield name
    connection = _connect()
    connection.channel().queue_delete(queue=name)
    connection.close()


def _publish(queue: str, event: dict[str, Any]) -> None:
    connection = _connect()
    connection.channel().basic_publish(
        exchange="",
        routing_key=queue,
        body=json.dumps(event).encode(),
        properties=pika.BasicProperties(delivery_mode=2, message_id=event["eventId"]),
    )
    connection.close()


def _get(channel: Any, queue: str, timeout: float = 5.0) -> tuple[Any, Any, bytes] | None:
    deadline = time.monotonic() + timeout
    while True:
        method, properties, body = channel.basic_get(queue=queue, auto_ack=False)
        if method is not None:
            return method, properties, body
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)


def _effects() -> tuple[int, int, int]:
    return InboxEvent.objects.count(), InboxNotification.objects.count(), NotificationRecord.objects.count()


def _restart_and_consume(queue: str) -> tuple[Any, tuple[bool, str, list[Any]]]:
    """The restarted consumer: a new connection receives the redelivery and handles it with the real consumer."""
    connection = _connect()
    channel = connection.channel()
    received = _get(channel, queue)
    assert received is not None, "the unacknowledged message was lost instead of redelivered"
    method, properties, body = received
    method.routing_key = TicketPurchasedV1.ROUTING_KEY  # delivered through the default exchange in this test
    outcome = NotificationEventConsumer(channel=channel).on_message(channel, method, properties, body)
    assert _get(channel, queue, timeout=1) is None, "the queue still holds the message after the ack"
    connection.close()
    return method, outcome


def test_fr_crash_1_crash_before_commit_is_redelivered_and_processed_once(queue: str) -> None:
    event = purchase_event()
    _publish(queue, event)

    crashed = _connect()
    method, _, body = _get(crashed.channel(), queue)  # type: ignore[misc]
    assert method.redelivered is False
    # The process dies inside the transaction, after the inbox row and before the notification: nothing commits.
    with patch("notifications.events.ticket_purchased.create_inbox_notification", side_effect=SystemExit("killed")):
        with pytest.raises(SystemExit):
            handle_event_message(body, routing_key=TicketPurchasedV1.ROUTING_KEY)
    crashed.close()  # connection gone, no ack and no nack: RabbitMQ requeues the message
    assert _effects() == (0, 0, 0)

    redelivery, (success, status, records) = _restart_and_consume(queue)

    assert redelivery.redelivered is True
    assert (success, status, len(records)) == (True, "processed", 1)
    assert _effects() == (1, 1, 1)
    assert str(InboxNotification.objects.get().passenger_id) == event["payload"]["passengerId"]


def test_fr_crash_2_crash_after_commit_before_ack_leaves_one_effect(queue: str) -> None:
    event = purchase_event()
    _publish(queue, event)

    crashed = _connect()
    method, _, body = _get(crashed.channel(), queue)  # type: ignore[misc]
    assert handle_event_message(body, routing_key=TicketPurchasedV1.ROUTING_KEY)[1] == "processed"
    crashed.close()  # committed, then died before basic_ack
    assert _effects() == (1, 1, 1)

    redelivery, (success, status, records) = _restart_and_consume(queue)

    assert redelivery.redelivered is True
    assert (success, status, records) == (True, "already_processed", [])
    assert _effects() == (1, 1, 1)  # the redelivery added nothing
