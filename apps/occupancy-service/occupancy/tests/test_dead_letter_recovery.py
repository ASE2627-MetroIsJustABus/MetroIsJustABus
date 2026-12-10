"""NFR-016: failed events are retained with their error context and recovered by a controlled replay (MET-95).

Real RabbitMQ and PostgreSQL, like the other broker tests of this service. Spec:
.ai/sdd/specs/dead-letter-recovery/requirements.md (DLR-01 to DLR-05).
"""

import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from io import StringIO
from typing import Any

import pika
import pytest
from django.conf import settings
from django.core.management import call_command
from metro_common.dead_letter import DeadLetterEntry, DeadLetterQueue

from occupancy.events.consumer import OccupancyEventConsumer
from occupancy.events.handler import handle_event_message
from occupancy.models import BoardingObservation, OccupancyEstimate
from occupancy.tests.test_idempotency import (
    _broker_reachable,
    _FixedClock,
    _setup_shared_stop_trips,
    _validated_envelope_bytes,
)

ROUTING_KEY = "ticketing.ticket.validated"
FAILED_AT = datetime(2026, 12, 9, 8, 30, tzinfo=UTC)


def _wait_for(condition: Callable[[], bool], drain: Callable[[], object], timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        drain()
        if condition():
            return True
        time.sleep(0.05)
    return condition()


def _dlq_depth(channel: Any, dlq: str) -> int:
    return int(channel.queue_declare(queue=dlq, passive=True).method.message_count)


def _depth_settles(channel: Any, queue: str, expected: int) -> bool:
    """Read the queue depth until it reaches ``expected``.

    Acks and requeues (``basic_nack``) sent on another channel or connection have no broker reply, and RabbitMQ
    orders operations only within one channel, so a single passive declare on ``channel`` can run before they land.
    """
    return _wait_for(lambda: _dlq_depth(channel, queue) == expected, lambda: None)


def _command_lines(*args: str) -> list[dict[str, Any]]:
    out = StringIO()
    call_command("dead_letters", *args, stdout=out, stderr=StringIO())
    return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


@pytest.mark.integration
@pytest.mark.failure
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("NFR-016")
def test_exhausted_event_is_retained_with_context_and_replayed_once_without_duplicate_effect() -> None:
    if not _broker_reachable():
        pytest.skip(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}")

    now = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    stop_id, trip_a, _trip_b = _setup_shared_stop_trips(now)
    suffix = uuid.uuid4().hex[:8]
    exchange = f"metro.events.test-{suffix}"
    queue = f"occupancy-service.events.test-{suffix}"
    dlq = f"{queue}.dlq"
    event_id = uuid.uuid4()
    body = _validated_envelope_bytes(event_id, stop_id, now)
    poison = b"{deliberately-unprocessable"
    store = {"available": False, "attempts": 0}

    def _handler(raw: bytes | str) -> dict[str, object]:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        if text.startswith('{"') and json.loads(text).get("eventId") == str(event_id):
            store["attempts"] += 1
            if not store["available"]:
                raise RuntimeError("projection store unavailable (controlled fault)")
        return handle_event_message(raw, clock=_FixedClock(now))

    conn = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=int(settings.RABBITMQ_PORT),
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
        )
    )
    admin = conn.channel()
    consumer = OccupancyEventConsumer(
        exchange=exchange,
        queue=queue,
        dlq=dlq,
        retry_delays_ms=(100, 200),
        message_handler=_handler,
        clock=_FixedClock(FAILED_AT),
    )
    before = OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings
    try:
        consumer.setup_topology()
        props = pika.BasicProperties(
            delivery_mode=2, message_id=str(event_id), correlation_id="corr-met-95", content_type="application/json"
        )
        admin.basic_publish(exchange=exchange, routing_key=ROUTING_KEY, body=body, properties=props)
        admin.basic_publish(
            exchange=exchange, routing_key=ROUTING_KEY, body=poison, properties=pika.BasicProperties(delivery_mode=2)
        )

        # 1. Retries exhaust (1 attempt + 2 retries) and both failures are retained; nothing is applied.
        assert _wait_for(lambda: _dlq_depth(admin, dlq) == 2, lambda: consumer.drain_available(10))
        assert store["attempts"] == 3
        assert _depth_settles(admin, queue, 0)
        assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == before
        assert not BoardingObservation.objects.filter(event_id=event_id).exists()

        # 2. Inspection shows payload and diagnostic context and removes nothing.
        inspector = DeadLetterQueue(
            consumer.channel, dlq, properties_factory=pika.BasicProperties, confirm_mode_enabled=True
        )
        entries = {e.event_id: e for e in inspector.inspect(limit=10)}
        assert _depth_settles(admin, dlq, 2)
        failed: DeadLetterEntry = entries[str(event_id)]
        assert failed.body == body
        assert failed.error_type == "RuntimeError"
        assert failed.error_message == "projection store unavailable (controlled fault)"
        assert failed.retries == 2
        assert failed.routing_key == ROUTING_KEY
        assert failed.failure_queue == queue
        assert failed.failed_at == "2026-12-09T08:30:00Z"
        assert failed.correlation_id == "corr-idem"
        assert failed.message_id == str(event_id)
        poisoned = entries[None]
        assert poisoned.body == poison
        assert poisoned.error_type == "PoisonEventError"
        assert poisoned.retries == 0

        listed = _command_lines("--queue", queue, "list", "--limit", "10")
        assert {row["eventId"] for row in listed} == {str(event_id), None}
        assert all("body" not in row for row in listed)
        assert _depth_settles(admin, dlq, 2)

        # 3. Cause fixed: replay only the selected event. It is applied once; the poison message stays retained.
        store["available"] = True
        replayed = _command_lines("--queue", queue, "replay", "--event-id", str(event_id))
        assert [row["replayed"]["eventId"] for row in replayed] == [str(event_id)]
        assert _depth_settles(admin, dlq, 1)
        assert _wait_for(
            lambda: OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("0.7500"),
            lambda: consumer.drain_available(10),
        )
        assert store["attempts"] == 4
        assert BoardingObservation.objects.filter(event_id=event_id).count() == 1

        # 4. A second copy of the same event (duplicate dead-letter copy or repeated replay) has no further effect.
        admin.basic_publish(exchange="", routing_key=queue, body=body, properties=props)
        assert _wait_for(lambda: _dlq_depth(admin, queue) == 0, lambda: consumer.drain_available(10))
        consumer.drain_available(10)
        assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("0.7500")
        assert BoardingObservation.objects.filter(event_id=event_id).count() == 1

        # 5. Replaying a still-unprocessable message returns it to the DLQ once, with its replay recorded: no loop.
        assert len(_command_lines("--queue", queue, "replay", "--all")) == 1
        assert _wait_for(lambda: _dlq_depth(admin, dlq) == 1, lambda: consumer.drain_available(10))
        (again,) = inspector.inspect(limit=10)
        assert again.body == poison
        assert again.replay_count == 1
        assert again.error_type == "PoisonEventError"
        assert _depth_settles(admin, queue, 0)
    finally:
        consumer.close()
        for name in (queue, dlq, f"{queue}.retry.1", f"{queue}.retry.2"):
            try:
                admin.queue_delete(queue=name)
            except Exception:
                pass
        try:
            admin.exchange_delete(exchange=exchange)
        except Exception:
            pass
        conn.close()


@pytest.mark.req("NFR-016")
def test_unconfirmed_dead_letter_copy_falls_back_to_broker_dead_lettering() -> None:
    """If the DLQ copy is not confirmed, the delivery is rejected (requeue=False) so the broker still retains it."""
    from unittest.mock import MagicMock

    channel = MagicMock()
    channel.basic_publish.side_effect = pika.exceptions.UnroutableError([])
    consumer = OccupancyEventConsumer(
        connection=MagicMock(is_closed=False),
        channel=channel,
        retry_delays_ms=(),
        message_handler=MagicMock(side_effect=RuntimeError("boom")),
    )
    consumer.setup_topology()
    props = MagicMock(headers=None, content_type="application/json", message_id="m", correlation_id="c", type="T")
    assert consumer._process_delivery(channel, MagicMock(delivery_tag=7), props, b"{}") is False
    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=7, requeue=False)


@pytest.mark.req("NFR-016")
def test_channel_without_publisher_confirms_keeps_broker_dead_lettering() -> None:
    from unittest.mock import MagicMock

    channel = MagicMock(spec=["basic_ack", "basic_nack", "basic_publish"])
    consumer = OccupancyEventConsumer(
        channel=channel, retry_delays_ms=(), message_handler=MagicMock(side_effect=RuntimeError("boom"))
    )
    consumer._process_delivery(channel, MagicMock(delivery_tag=3), MagicMock(headers=None), b"{}")
    channel.basic_publish.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=3, requeue=False)
