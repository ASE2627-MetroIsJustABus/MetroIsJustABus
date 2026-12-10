"""NFR-016: a failed event is retained with its error context and recovered by a controlled replay (MET-95).

Real RabbitMQ and PostgreSQL (CI: "Verify message ordering on PostgreSQL and RabbitMQ"). Spec:
.ai/sdd/specs/dead-letter-recovery/requirements.md (DLR-01 to DLR-05).
"""

import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from io import StringIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from django.core.management import call_command

from inbox.models import InboxEvent, InboxNotification
from notifications.events.consumer import NotificationEventConsumer
from notifications.models import NotificationRecord
from notifications.tests.test_message_ordering import change, subscriber
from preferences.models import NotificationChannel

ROUTING_KEY = "core.disruption.created"
FAILED_AT = datetime(2026, 12, 9, 8, 30, tzinfo=UTC)


def _depth(channel: Any, queue: str) -> int:
    return int(channel.queue_declare(queue=queue, passive=True).method.message_count)


def _wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _command_lines(*args: str) -> list[dict[str, Any]]:
    out = StringIO()
    call_command("dead_letters", *args, stdout=out, stderr=StringIO())
    return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


@pytest.mark.integration
@pytest.mark.failure
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("NFR-016")
def test_failed_event_is_retained_with_context_and_replayed_once_without_duplicate_effect() -> None:
    import pika
    from metro_common.dead_letter import DeadLetterQueue

    person = subscriber()
    event_id = uuid.uuid4()
    body = json.dumps(change(event_id, datetime(2026, 12, 9, 8, tzinfo=UTC))).encode()
    suffix = uuid.uuid4().hex[:8]
    exchange = f"metro.events.test-{suffix}"
    queue = f"notification-service.events.test-{suffix}"
    dlq = f"{queue}.dlq"

    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("in-app store unavailable (controlled fault)")

    consumer = NotificationEventConsumer(
        exchange=exchange,
        queue=queue,
        dlq=dlq,
        routing_keys=(ROUTING_KEY,),
        dispatchers={NotificationChannel.IN_APP: unavailable},
        clock=lambda: FAILED_AT,
    )
    try:
        consumer.connect()
        consumer.setup_topology()
        channel = consumer.channel
        props = pika.BasicProperties(
            delivery_mode=2, message_id=str(event_id), correlation_id="met93-ordering", content_type="application/json"
        )
        channel.basic_publish(exchange=exchange, routing_key=ROUTING_KEY, body=body, properties=props, mandatory=True)
        assert _wait_for(lambda: _depth(channel, queue) == 1)

        # 1. The failing event is retained in the DLQ with payload and context; nothing was committed.
        assert consumer.consume_batch(5) == 1
        assert _wait_for(lambda: _depth(channel, dlq) == 1)
        assert _depth(channel, queue) == 0
        assert (
            InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 0
        )

        # 2. Inspection is non-destructive and shows the diagnostic context.
        inspector = DeadLetterQueue(channel, dlq, properties_factory=pika.BasicProperties, confirm_mode_enabled=True)
        (entry,) = inspector.inspect()
        assert _wait_for(lambda: _depth(channel, dlq) == 1)
        assert entry.body == body
        assert entry.event_id == str(event_id) and entry.message_id == str(event_id)
        assert entry.event_type == "DisruptionCreated" and entry.producer == "core-backend"
        assert entry.correlation_id == "met93-ordering"
        assert entry.error_type == "RuntimeError"
        assert entry.error_message == "in-app store unavailable (controlled fault)"
        assert entry.routing_key == ROUTING_KEY
        assert entry.failure_queue == queue
        assert entry.failed_at == "2026-12-09T08:30:00Z"
        assert entry.retries == 0
        listed = _command_lines("--queue", queue, "list")
        assert [row["eventId"] for row in listed] == [str(event_id)] and "body" not in listed[0]
        assert _command_lines("--queue", queue, "list", "--show-payload")[0]["body"] == body.decode()
        assert _wait_for(lambda: _depth(channel, dlq) == 1)

        # 3. Cause fixed: a selected replay is applied exactly once.
        consumer.dispatchers = None
        replayed = _command_lines("--queue", queue, "replay", "--event-id", str(event_id))
        assert [row["replayed"]["eventId"] for row in replayed] == [str(event_id)]
        assert _depth(channel, dlq) == 0
        assert _wait_for(lambda: _depth(channel, queue) == 1)
        assert consumer.consume_batch(5) == 1
        assert InboxEvent.objects.filter(event_id=event_id).count() == 1
        assert InboxNotification.objects.filter(passenger_id=person).count() == 1
        assert NotificationRecord.objects.filter(passenger_id=person, channel=NotificationChannel.IN_APP).count() == 1

        # 4. A second copy (duplicate dead-letter copy or repeated replay) has no further effect.
        channel.basic_publish(exchange="", routing_key=queue, body=body, properties=props, mandatory=True)
        assert _wait_for(lambda: _depth(channel, queue) == 1)
        assert consumer.consume_batch(5) == 1
        assert InboxNotification.objects.filter(passenger_id=person).count() == 1
        assert NotificationRecord.objects.filter(passenger_id=person).count() == 1
        assert _depth(channel, queue) == _depth(channel, dlq) == 0
    finally:
        if consumer.channel is not None and consumer.channel.is_open:
            consumer.channel.queue_delete(queue=queue)
            consumer.channel.queue_delete(queue=dlq)
            consumer.channel.exchange_delete(exchange=exchange)
        consumer.stop()


@pytest.mark.django_db
@pytest.mark.req("NFR-016")
def test_dead_letter_copy_on_confirm_channel_carries_context_and_acks_after_confirmation() -> None:
    subscriber()
    event = change(uuid.uuid4(), datetime(2026, 12, 1, tzinfo=UTC))

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("controlled dispatcher failure")

    channel = Mock()
    consumer = NotificationEventConsumer(
        channel=channel, dispatchers={NotificationChannel.IN_APP: fail}, clock=lambda: FAILED_AT
    )
    consumer.setup_topology()
    channel.confirm_delivery.assert_called_once_with()
    method = SimpleNamespace(delivery_tag=4, routing_key=ROUTING_KEY, exchange="metro.events")
    assert consumer.on_message(channel, method, None, event)[0] is False
    sent = channel.basic_publish.call_args.kwargs
    assert sent["exchange"] == "metro.events.dlx" and sent["routing_key"] == "notification-service.events.dlq"
    assert sent["mandatory"] is True and json.loads(sent["body"]) == event
    headers = sent["properties"].headers
    assert headers["x-failure-error-type"] == "RuntimeError"
    assert headers["x-original-routing-key"] == ROUTING_KEY
    assert headers["x-failure-failed-at"] == "2026-12-09T08:30:00Z"
    channel.basic_ack.assert_called_once_with(delivery_tag=4)
    channel.basic_nack.assert_not_called()
    assert InboxEvent.objects.count() == NotificationRecord.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.req("NFR-016")
def test_unconfirmed_dead_letter_copy_falls_back_to_broker_dead_lettering() -> None:
    subscriber()
    event = change(uuid.uuid4(), datetime(2026, 12, 1, tzinfo=UTC))

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("controlled dispatcher failure")

    channel = Mock()
    channel.basic_publish.side_effect = RuntimeError("unroutable")
    consumer = NotificationEventConsumer(channel=channel, dispatchers={NotificationChannel.IN_APP: fail})
    consumer.setup_topology()
    method = SimpleNamespace(delivery_tag=5, routing_key=ROUTING_KEY, exchange="metro.events")
    assert consumer.on_message(channel, method, None, event)[0] is False
    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=5, requeue=False)
