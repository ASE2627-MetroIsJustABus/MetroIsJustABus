import json
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pika
import pytest
from django.conf import settings
from django.db import connection, connections

from occupancy import services
from occupancy.events.consumer import DEFAULT_DLX, DEFAULT_EXCHANGE, OccupancyEventConsumer
from occupancy.events.handler import handle_event_message
from occupancy.models import (
    BoardingAttribution,
    BoardingObservation,
    HistoricalDemandWeight,
    InboxEvent,
    OccupancyEstimate,
    OperationalStatus,
    TripCapacity,
    TripScheduleProjection,
)

pytestmark = [pytest.mark.django_db]


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _setup_shared_stop_trips(now: datetime) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create a shared stop served by two lines with 3:1 historical demand weights (0.75 / 0.25 split)."""
    stop_id = uuid.uuid4()
    line_a = uuid.uuid4()
    line_b = uuid.uuid4()
    trip_a = uuid.uuid4()
    trip_b = uuid.uuid4()
    dep_a = now + timedelta(minutes=10)
    dep_b = now + timedelta(minutes=15)

    for tid, lid, code, dep in ((trip_a, line_a, "LA", dep_a), (trip_b, line_b, "LB", dep_b)):
        services.sync_trip_projection(
            services.TripProjectionInput(
                trip_id=tid,
                line_id=lid,
                line_code=code,
                service_date=dep.date(),
                public_identifier=f"{code}-{dep.strftime('%H%M')}",
                stops=[
                    services.TripStopProjectionInput(
                        stop_id=stop_id,
                        position=1,
                        scheduled_departure_at=dep,
                        effective_departure_at=dep,
                    )
                ],
            ),
            clock=_FixedClock(now),
        )
        TripCapacity.objects.create(
            trip_id=tid,
            service_date=dep.date(),
            capacity=40,
            source=TripCapacity.Source.TRIP_OVERRIDE,
        )
        services.recalculate_trip_occupancy_estimate(tid, dep.date(), clock=_FixedClock(now))

    HistoricalDemandWeight.objects.create(
        stop_id=stop_id,
        line_id=line_a,
        window_start_hour=0,
        window_end_hour=24,
        weight=Decimal("3.0000"),
    )
    HistoricalDemandWeight.objects.create(
        stop_id=stop_id,
        line_id=line_b,
        window_start_hour=0,
        window_end_hour=24,
        weight=Decimal("1.0000"),
    )
    return stop_id, trip_a, trip_b


def _validated_envelope_bytes(event_id: uuid.UUID, stop_id: uuid.UUID, validated_at: datetime) -> bytes:
    return json.dumps(
        {
            "eventId": str(event_id),
            "type": "TicketValidated",
            "version": 1,
            "producer": "ticketing-service",
            "occurredAt": validated_at.isoformat(),
            "correlationId": "corr-idem",
            "payload": {
                "validationId": str(uuid.uuid4()),
                "validatorId": str(uuid.uuid4()),
                "stopId": str(stop_id),
                "validatedAt": validated_at.isoformat(),
            },
        }
    ).encode("utf-8")


@pytest.mark.req("FR-055")
@pytest.mark.req("NFR-013")
@pytest.mark.req("NFR-022")
def test_duplicate_and_distinct_events_preserve_shared_stop_split_shares_and_aggregates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    stop_id, trip_a, trip_b = _setup_shared_stop_trips(now)

    event_1 = uuid.uuid4()
    event_2 = uuid.uuid4()

    # Simulated mid-transaction rollback leaves neither InboxEvent nor BoardingObservation behind.
    orig_recalc = services.recalculate_trip_occupancy_estimate

    def _fail_once(*_args: object, **_kwargs: object) -> OccupancyEstimate:
        raise RuntimeError("interrupted before commit")

    monkeypatch.setattr(services, "recalculate_trip_occupancy_estimate", _fail_once)
    with pytest.raises(RuntimeError, match="interrupted before commit"):
        handle_event_message(_validated_envelope_bytes(event_1, stop_id, now), clock=_FixedClock(now))
    assert InboxEvent.objects.filter(event_id=event_1).count() == 0
    assert BoardingObservation.objects.filter(event_id=event_1).count() == 0
    monkeypatch.setattr(services, "recalculate_trip_occupancy_estimate", orig_recalc)

    # 1. First successful delivery splits 0.75 / 0.25 across Trip A and Trip B.
    first = handle_event_message(_validated_envelope_bytes(event_1, stop_id, now), clock=_FixedClock(now))
    assert first["status"] == "PROCESSED"
    est_a1 = OccupancyEstimate.objects.get(trip_id=trip_a)
    est_b1 = OccupancyEstimate.objects.get(trip_id=trip_b)
    assert est_a1.estimated_boardings == Decimal("0.7500")
    assert est_a1.estimated_available_capacity == 39
    assert est_b1.estimated_boardings == Decimal("0.2500")
    assert est_b1.estimated_available_capacity == 40

    # 2. Duplicate redelivery of event_1 -> no change to per-trip estimates, total shares, or demand aggregates.
    dup = handle_event_message(
        _validated_envelope_bytes(event_1, stop_id, now),
        clock=_FixedClock(now + timedelta(seconds=5)),
    )
    assert dup["status"] == "DUPLICATE"
    est_a_dup = OccupancyEstimate.objects.get(trip_id=trip_a)
    est_b_dup = OccupancyEstimate.objects.get(trip_id=trip_b)
    assert est_a_dup.estimated_boardings == Decimal("0.7500")
    assert est_b_dup.estimated_boardings == Decimal("0.2500")
    assert BoardingObservation.objects.filter(stop_id=stop_id).count() == 1
    assert BoardingAttribution.objects.filter(observation__stop_id=stop_id).count() == 2

    # 3. Distinct event_2 -> adds one more conserved 0.75 / 0.25 contribution -> 1.5000 and 0.5000.
    second = handle_event_message(
        _validated_envelope_bytes(event_2, stop_id, now + timedelta(seconds=10)),
        clock=_FixedClock(now),
    )
    assert second["status"] == "PROCESSED"
    est_a2 = OccupancyEstimate.objects.get(trip_id=trip_a)
    est_b2 = OccupancyEstimate.objects.get(trip_id=trip_b)
    assert est_a2.estimated_boardings == Decimal("1.5000")
    assert est_a2.estimated_available_capacity == 38
    assert est_b2.estimated_boardings == Decimal("0.5000")
    assert est_b2.estimated_available_capacity == 39
    assert est_a2.estimated_boardings + est_b2.estimated_boardings == Decimal("2.0000")
    assert BoardingObservation.objects.filter(stop_id=stop_id).count() == 2
    assert InboxEvent.objects.count() == 2


@pytest.mark.req("FR-055")
@pytest.mark.req("NFR-014")
@pytest.mark.req("NFR-022")
def test_out_of_order_boarding_and_trip_events_and_failed_trip_event_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    stop_id, trip_a, trip_b = _setup_shared_stop_trips(now)
    disruption_id = uuid.uuid4()

    def _trip_event_bytes(event_id: uuid.UUID, event_type: str, status: str, ver: int, occurred: datetime) -> bytes:
        return json.dumps(
            {
                "eventId": str(event_id),
                "type": event_type,
                "version": 1,
                "producer": "core-backend",
                "occurredAt": occurred.isoformat(),
                "correlationId": "corr-trip-idem",
                "payload": {
                    "entityId": str(trip_a),
                    "tripId": str(trip_a),
                    "publicIdentifier": "LA-1010",
                    "disruptionId": str(disruption_id),
                    "disruptionVersion": ver,
                    "operationalStatus": status,
                    "delayMinutes": None,
                    "effectiveFrom": (now - timedelta(minutes=30)).isoformat(),
                    "effectiveTo": (now + timedelta(hours=1)).isoformat(),
                    "title": "Trip state",
                    "description": "State",
                    "lineId": str(TripScheduleProjection.objects.get(trip_id=trip_a).line_id),
                    "stopIds": [str(stop_id)],
                },
            }
        ).encode("utf-8")

    # 1. Failed TripRestored rolls back InboxEvent so redelivery applies v2 ON_TIME cleanly.
    restored_id = uuid.uuid4()
    orig_recalc = services.recalculate_trip_occupancy_estimate
    monkeypatch.setattr(
        services,
        "recalculate_trip_occupancy_estimate",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("db failure")),
    )
    with pytest.raises(RuntimeError, match="db failure"):
        handle_event_message(
            _trip_event_bytes(restored_id, "TripRestored", "ON_TIME", 2, now - timedelta(minutes=1)),
            clock=_FixedClock(now),
        )
    assert InboxEvent.objects.filter(event_id=restored_id).count() == 0
    monkeypatch.setattr(services, "recalculate_trip_occupancy_estimate", orig_recalc)

    res_v2 = handle_event_message(
        _trip_event_bytes(restored_id, "TripRestored", "ON_TIME", 2, now - timedelta(minutes=1)),
        clock=_FixedClock(now),
    )
    assert res_v2["status"] == "PROCESSED"
    assert res_v2["applied"] is True

    # 2. Out-of-order older TripCancelled (v1) arriving AFTER TripRestored (v2) is ignored!
    res_v1 = handle_event_message(
        _trip_event_bytes(uuid.uuid4(), "TripCancelled", "CANCELLED", 1, now - timedelta(minutes=2)),
        clock=_FixedClock(now),
    )
    assert res_v1["status"] == "PROCESSED"
    assert res_v1["applied"] is False
    assert TripScheduleProjection.objects.get(trip_id=trip_a).operational_status == OperationalStatus.ON_TIME

    # 3. Out-of-order distinct boarding events both contribute without dropping the earlier timestamp.
    handle_event_message(
        _validated_envelope_bytes(uuid.uuid4(), stop_id, now + timedelta(minutes=5)), clock=_FixedClock(now)
    )
    handle_event_message(
        _validated_envelope_bytes(uuid.uuid4(), stop_id, now + timedelta(minutes=1)), clock=_FixedClock(now)
    )

    assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("1.5000")
    assert OccupancyEstimate.objects.get(trip_id=trip_b).estimated_boardings == Decimal("0.5000")


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-055")
@pytest.mark.req("NFR-013")
def test_eight_parallel_distinct_and_duplicate_boarding_events_on_postgresql() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL parallel row-lock concurrency test")

    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    stop_id, trip_a, trip_b = _setup_shared_stop_trips(now)

    # 1. 8 distinct boarding events in parallel -> total 8.0 boardings (6.0000 on Trip A, 2.0000 on Trip B).
    workers = 8
    barrier_distinct = threading.Barrier(workers)

    def _deliver_distinct(idx: int) -> str:
        try:
            body = _validated_envelope_bytes(uuid.uuid4(), stop_id, now + timedelta(seconds=idx))
            barrier_distinct.wait(timeout=5)
            return str(handle_event_message(body, clock=_FixedClock(now))["status"])
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        statuses = [f.result() for f in [pool.submit(_deliver_distinct, i) for i in range(workers)]]

    assert statuses == ["PROCESSED"] * workers
    assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("6.0000")
    assert OccupancyEstimate.objects.get(trip_id=trip_b).estimated_boardings == Decimal("2.0000")

    # 2. 8 parallel deliveries of the SAME event_id -> processed once (total becomes 6.7500 and 2.2500).
    shared_event_id = uuid.uuid4()
    barrier_dup = threading.Barrier(workers)

    def _deliver_same() -> str:
        try:
            body = _validated_envelope_bytes(shared_event_id, stop_id, now + timedelta(seconds=30))
            barrier_dup.wait(timeout=5)
            return str(handle_event_message(body, clock=_FixedClock(now))["status"])
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        dup_statuses = [f.result() for f in [pool.submit(_deliver_same) for _ in range(workers)]]

    assert dup_statuses.count("PROCESSED") == 1
    assert dup_statuses.count("DUPLICATE") == workers - 1
    assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("6.7500")
    assert OccupancyEstimate.objects.get(trip_id=trip_b).estimated_boardings == Decimal("2.2500")
    assert BoardingObservation.objects.filter(event_id=shared_event_id).count() == 1


def _broker_reachable() -> bool:
    try:
        with socket.create_connection((settings.RABBITMQ_HOST, int(settings.RABBITMQ_PORT)), timeout=1.0):
            return True
    except OSError:
        return False


def _poll_message(
    channel: pika.adapters.blocking_connection.BlockingChannel, queue: str, timeout: float
) -> bytes | None:
    deadline = time.monotonic() + timeout
    while True:
        method, _props, body = channel.basic_get(queue=queue, auto_ack=True)
        if method is not None and body is not None:
            return bytes(body)
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-055")
@pytest.mark.req("NFR-016")
def test_real_rabbitmq_bounded_retries_non_blocking_queue_and_isolated_dlq_routing() -> None:
    if not _broker_reachable():
        pytest.skip(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}")

    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    stop_id, trip_a, trip_b = _setup_shared_stop_trips(now)

    # Use test-isolated queue names while sharing the real metro.events and metro.events.dlx exchanges!
    suffix = uuid.uuid4().hex[:8]
    occ_queue = f"occupancy-service.events.test-{suffix}"
    occ_dlq = f"occupancy-service.events.test-{suffix}.dlq"
    notif_dlq = f"notification-service.events.test-{suffix}.dlq"

    conn = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=int(settings.RABBITMQ_PORT),
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
        )
    )
    admin_ch = conn.channel()
    created_queues = [occ_queue, occ_dlq, notif_dlq, f"{occ_queue}.retry.1", f"{occ_queue}.retry.2"]
    try:
        # Declare sibling notification DLQ on the shared metro.events.dlx with its own routing key (not '#').
        admin_ch.exchange_declare(exchange=DEFAULT_DLX, exchange_type="topic", durable=True)
        admin_ch.queue_declare(queue=notif_dlq, durable=True)
        admin_ch.queue_bind(queue=notif_dlq, exchange=DEFAULT_DLX, routing_key=notif_dlq)

        flaky_event_id = uuid.uuid4()
        healthy_event_id = uuid.uuid4()
        doomed_event_id = uuid.uuid4()
        attempts_by_event: dict[str, int] = {}

        def _controlled_handler(raw: bytes | str) -> dict[str, object]:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            if text.startswith("{"):
                try:
                    ev_id = json.loads(text).get("eventId", "")
                except ValueError:
                    ev_id = ""
                if ev_id == str(flaky_event_id):
                    attempts_by_event[ev_id] = attempts_by_event.get(ev_id, 0) + 1
                    if attempts_by_event[ev_id] == 1:
                        raise RuntimeError("transient db error on attempt 1")
                elif ev_id == str(doomed_event_id):
                    attempts_by_event[ev_id] = attempts_by_event.get(ev_id, 0) + 1
                    raise RuntimeError("persistent db error across all retries")
            return handle_event_message(raw, clock=_FixedClock(now))

        consumer = OccupancyEventConsumer(
            queue=occ_queue,
            dlq=occ_dlq,
            retry_delays_ms=(1000, 1500),
            message_handler=_controlled_handler,
        )
        consumer.setup_topology()

        # 1. Poison message -> dead-lettered to occ_dlq ONLY, never leaking to notif_dlq!
        admin_ch.basic_publish(
            exchange=DEFAULT_EXCHANGE,
            routing_key="ticketing.ticket.validated",
            body=b"{malformed-poison-json",
            properties=pika.BasicProperties(delivery_mode=2),
        )
        consumer.drain_available(max_messages=5)
        assert _poll_message(admin_ch, occ_dlq, timeout=2.0) == b"{malformed-poison-json"
        assert _poll_message(admin_ch, notif_dlq, timeout=0.2) is None

        # 2. Flaky message followed by healthy message: flaky enters retry.1 without blocking healthy!
        admin_ch.basic_publish(
            exchange=DEFAULT_EXCHANGE,
            routing_key="ticketing.ticket.validated",
            body=_validated_envelope_bytes(flaky_event_id, stop_id, now),
            properties=pika.BasicProperties(delivery_mode=2),
        )
        admin_ch.basic_publish(
            exchange=DEFAULT_EXCHANGE,
            routing_key="ticketing.ticket.validated",
            body=_validated_envelope_bytes(healthy_event_id, stop_id, now + timedelta(seconds=1)),
            properties=pika.BasicProperties(delivery_mode=2),
        )
        consumer.drain_available(max_messages=5)
        # Healthy event processed immediately even while flaky event is waiting in retry.1!
        assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("0.7500")

        # Poll consumer until flaky_event_id returns from retry.1 after 1000ms TTL and succeeds!
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            consumer.drain_available(max_messages=5)
            if OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("1.5000"):
                break
            time.sleep(0.05)

        assert OccupancyEstimate.objects.get(trip_id=trip_a).estimated_boardings == Decimal("1.5000")
        assert OccupancyEstimate.objects.get(trip_id=trip_b).estimated_boardings == Decimal("0.5000")
        assert attempts_by_event[str(flaky_event_id)] == 2

        # 3. Persistent failure exhausts bounded retries (1 initial + 2 retries = 3 attempts) and lands in occ_dlq!
        admin_ch.basic_publish(
            exchange=DEFAULT_EXCHANGE,
            routing_key="ticketing.ticket.validated",
            body=_validated_envelope_bytes(doomed_event_id, stop_id, now + timedelta(seconds=2)),
            properties=pika.BasicProperties(delivery_mode=2),
        )
        dead_body: bytes | None = None
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            consumer.drain_available(max_messages=5)
            dead_body = _poll_message(admin_ch, occ_dlq, timeout=0.05)
            if dead_body is not None:
                break
            time.sleep(0.05)

        assert dead_body is not None
        assert json.loads(dead_body)["eventId"] == str(doomed_event_id)
        assert attempts_by_event[str(doomed_event_id)] == 3
        assert _poll_message(admin_ch, notif_dlq, timeout=0.2) is None
        consumer.close()
    finally:
        for q in created_queues:
            try:
                admin_ch.queue_delete(queue=q)
            except Exception:
                pass
        conn.close()
