"""NFR-031 / MET-105: measure the occupancy consume leg against the propagation bounds.

Leg measured: broker publish of an accepted `TicketValidated` -> committed `OccupancyEstimate` that includes the
boarding (observation points t1 -> t2 in .ai/sdd/specs/eventual-consistency/design.md section 3). The relay leg
(validation commit -> publish) is measured with the real service processes by
tests/system/run_propagation_delay.py.

Bounds (requirements EC-02, EC-03, proposed 2026-12-09, team-approved 2026-12-10):
- normal path: visible within 30 s;
- recovery path: a backlog retained while the consumer was stopped is fully visible within 60 s of consumer start.

The consumer runs in its continuous mode (`start_consuming`) in a thread, on real RabbitMQ and PostgreSQL, with the
production retry delays. Measured values are printed so the CI log is evidence (`pytest -s`) and asserted against
the bound; a result over the bound fails the test (EC-06).
"""

import functools
import statistics
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pika
import pytest
from django.conf import settings
from django.db import connections

from occupancy.events.consumer import DEFAULT_EXCHANGE, DEFAULT_RETRY_DELAYS_MS, OccupancyEventConsumer
from occupancy.events.handler import handle_event_message
from occupancy.models import BoardingObservation, OccupancyEstimate
from occupancy.tests.test_idempotency import (
    _broker_reachable,
    _FixedClock,
    _setup_shared_stop_trips,
    _validated_envelope_bytes,
)

NORMAL_BOUND_S = 30.0
RECOVERY_BOUND_S = 60.0
NORMAL_SAMPLES = 20
RECOVERY_BACKLOG = 500
# Each boarding at the shared stop adds 0.75 to trip A (3:1 historical demand split, see _setup_shared_stop_trips).
SHARE_A = Decimal("0.7500")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db(transaction=True),
    pytest.mark.req("NFR-031"),
]

Handler = Callable[[bytes | str], dict[str, object]]


@pytest.fixture
def broker() -> Iterator[tuple[pika.adapters.blocking_connection.BlockingChannel, str]]:
    """Admin channel and an isolated consumer queue name on the shared metro.events exchange."""
    if not _broker_reachable():
        pytest.skip(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}")
    queue = f"occupancy-service.events.nfr031-{uuid.uuid4().hex[:8]}"
    conn = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=int(settings.RABBITMQ_PORT),
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
        )
    )
    channel = conn.channel()
    # Publisher confirms, like the outbox relay: a publish returns once the broker has the message.
    channel.confirm_delivery()
    try:
        yield channel, queue
    finally:
        retry_queues = [f"{queue}.retry.{i}" for i in range(1, len(DEFAULT_RETRY_DELAYS_MS) + 1)]
        for name in (queue, f"{queue}.dlq", *retry_queues):
            try:
                channel.queue_delete(queue=name)
            except Exception:  # noqa: S110  # best-effort cleanup of a test queue that may not exist
                pass
        conn.close()


def _consumer(queue: str, handler: Handler) -> OccupancyEventConsumer:
    return OccupancyEventConsumer(
        queue=queue, dlq=f"{queue}.dlq", retry_delays_ms=DEFAULT_RETRY_DELAYS_MS, message_handler=handler
    )


@contextmanager
def _running_consumer(queue: str, handler: Handler) -> Iterator[float]:
    """Run the continuous consumer in a thread; yield the monotonic time at which it started consuming."""
    holder: list[OccupancyEventConsumer] = []
    ready = threading.Event()

    def _run() -> None:
        consumer = _consumer(queue, handler)
        holder.append(consumer)
        try:
            consumer.setup_topology()
            ready.set()
            consumer.start_consuming()
        finally:
            consumer.close()
            connections.close_all()  # the thread's own Django DB connection

    thread = threading.Thread(target=_run, daemon=True)
    started = time.monotonic()
    thread.start()
    assert ready.wait(timeout=10), "consumer did not start"
    try:
        yield started
    finally:
        consumer = holder[0]
        assert consumer.connection is not None and consumer.channel is not None
        consumer.connection.add_callback_threadsafe(consumer.channel.stop_consuming)
        thread.join(timeout=10)


def _publish(channel: pika.adapters.blocking_connection.BlockingChannel, body: bytes) -> None:
    channel.basic_publish(
        exchange=DEFAULT_EXCHANGE,
        routing_key="ticketing.ticket.validated",
        body=body,
        properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
    )


def _wait_for_boardings(trip_id: uuid.UUID, expected: Decimal, timeout: float) -> float:
    """Poll the committed estimate until it reaches `expected`; return the monotonic time it was first seen."""
    deadline = time.monotonic() + timeout
    while True:
        boardings = OccupancyEstimate.objects.filter(trip_id=trip_id).values_list("estimated_boardings", flat=True)
        if boardings and boardings[0] == expected:
            return time.monotonic()
        if time.monotonic() >= deadline:
            raise AssertionError(f"estimate {list(boardings)} did not reach {expected} within {timeout} s")
        time.sleep(0.01)


def test_normal_path_validation_visible_in_occupancy_within_30_s(broker: tuple) -> None:
    channel, queue = broker
    now = datetime.now(UTC)
    stop_id, trip_a, _trip_b = _setup_shared_stop_trips(now)
    handler = functools.partial(handle_event_message, clock=_FixedClock(now))

    delays: list[float] = []
    with _running_consumer(queue, handler):
        for i in range(1, NORMAL_SAMPLES + 1):
            published = time.monotonic()
            _publish(channel, _validated_envelope_bytes(uuid.uuid4(), stop_id, now + timedelta(seconds=i)))
            # Wait past the bound so an over-bound sample is measured and reported, not cut off.
            visible = _wait_for_boardings(trip_a, SHARE_A * i, timeout=NORMAL_BOUND_S * 2)
            delays.append(visible - published)

    print(
        f"NFR031 occupancy normal: samples={len(delays)} "
        f"p50={statistics.median(delays):.3f}s max={max(delays):.3f}s bound={NORMAL_BOUND_S}s"
    )
    assert max(delays) <= NORMAL_BOUND_S


def test_worst_case_retry_ladder_stays_within_30_s(broker: tuple) -> None:
    """A transient failure on the first three attempts is retried at 1 s, 5 s and 15 s and still meets the bound."""
    channel, queue = broker
    now = datetime.now(UTC)
    stop_id, trip_a, _trip_b = _setup_shared_stop_trips(now)
    event_id = uuid.uuid4()
    attempts: list[float] = []

    def _flaky(raw: bytes | str) -> dict[str, object]:
        attempts.append(time.monotonic())
        if len(attempts) <= len(DEFAULT_RETRY_DELAYS_MS):
            raise RuntimeError("simulated transient database error")
        return handle_event_message(raw, clock=_FixedClock(now))

    with _running_consumer(queue, _flaky):
        published = time.monotonic()
        _publish(channel, _validated_envelope_bytes(event_id, stop_id, now))
        visible = _wait_for_boardings(trip_a, SHARE_A, timeout=NORMAL_BOUND_S * 2)

    delay = visible - published
    print(
        f"NFR031 occupancy retry ladder: attempts={len(attempts)} "
        f"retry_delays_ms={list(DEFAULT_RETRY_DELAYS_MS)} delay={delay:.3f}s bound={NORMAL_BOUND_S}s"
    )
    assert len(attempts) == len(DEFAULT_RETRY_DELAYS_MS) + 1
    assert BoardingObservation.objects.filter(event_id=event_id).count() == 1
    assert delay <= NORMAL_BOUND_S


def test_backlog_retained_during_outage_drains_within_60_s_of_consumer_start(broker: tuple) -> None:
    channel, queue = broker
    now = datetime.now(UTC)
    stop_id, trip_a, _trip_b = _setup_shared_stop_trips(now)
    handler = functools.partial(handle_event_message, clock=_FixedClock(now))

    # Outage: the queue exists (declared by an earlier run of the consumer) but no consumer is running.
    declarer = _consumer(queue, handler)
    declarer.setup_topology()
    declarer.close()
    for i in range(RECOVERY_BACKLOG):
        _publish(channel, _validated_envelope_bytes(uuid.uuid4(), stop_id, now + timedelta(milliseconds=i)))
    retained = channel.queue_declare(queue=queue, passive=True).method.message_count
    assert retained == RECOVERY_BACKLOG
    assert not OccupancyEstimate.objects.filter(trip_id=trip_a, estimated_boardings__gt=0).exists()

    # Recovery: the consumer starts and drains the backlog.
    with _running_consumer(queue, handler) as started:
        visible = _wait_for_boardings(trip_a, SHARE_A * RECOVERY_BACKLOG, timeout=RECOVERY_BOUND_S * 2)

    drain = visible - started
    print(
        f"NFR031 occupancy recovery: backlog={RECOVERY_BACKLOG} drained_after_start={drain:.3f}s "
        f"rate={RECOVERY_BACKLOG / drain:.0f}/s bound={RECOVERY_BOUND_S}s"
    )
    assert BoardingObservation.objects.count() == RECOVERY_BACKLOG
    assert drain <= RECOVERY_BOUND_S
