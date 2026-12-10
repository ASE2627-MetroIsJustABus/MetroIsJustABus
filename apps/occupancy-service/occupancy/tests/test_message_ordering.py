"""Independent expected-state checks for MET-93 snapshot reconciliation."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any  # Any: validated message dictionaries and injected HTTP/Pika test doubles.
from unittest.mock import Mock

import pytest
from metro_common.events import EventEnvelope, TripCancelledV1, TripRestoredV1

from occupancy import services
from occupancy.clients import CoreTripPayload
from occupancy.events.handler import PoisonEventError, handle_event_message
from occupancy.exceptions import CoreDependencyUnavailableError
from occupancy.models import InboxEvent, TripScheduleProjection
from occupancy.tests.test_idempotency import _FixedClock, _setup_shared_stop_trips, _validated_envelope_bytes

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-014"), pytest.mark.req("FR-051")]
NOW = datetime(2026, 12, 7, 10, tzinfo=UTC)


def trip_event(trip_id: uuid.UUID, disruption_id: uuid.UUID, version: int, status: str) -> str:
    model = TripCancelledV1 if status == "CANCELLED" else TripRestoredV1
    payload = model(
        entity_id=str(trip_id),
        trip_id=trip_id,
        disruption_id=disruption_id,
        disruption_version=version,
        operational_status=status,
        effective_from=NOW - timedelta(hours=1),
        effective_to=NOW + timedelta(hours=2),
        title="Controlled operational snapshot",
    )
    return EventEnvelope(
        event_id=uuid.uuid4(),
        type=model.TYPE,
        version=1,
        producer="core-backend",
        occurred_at=NOW,
        correlation_id="met93",
        payload=payload.model_dump(mode="json", by_alias=True),
    ).model_dump_json(by_alias=True)


def test_same_disruption_snapshot_order_and_same_version_conflict() -> None:
    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    disruption = uuid.uuid4()
    cancelled = trip_event(trip_id, disruption, 3, "CANCELLED")
    assert handle_event_message(cancelled, clock=_FixedClock(NOW))["applied"]
    before = TripScheduleProjection.objects.get(trip_id=trip_id)
    assert not handle_event_message(trip_event(trip_id, disruption, 1, "ON_TIME"), clock=_FixedClock(NOW))["applied"]
    identical_version = trip_event(trip_id, disruption, 3, "CANCELLED")
    assert not handle_event_message(identical_version, clock=_FixedClock(NOW))["applied"]
    conflicting = trip_event(trip_id, disruption, 3, "ON_TIME")
    with pytest.raises(PoisonEventError, match="same.*version"):
        handle_event_message(conflicting, clock=_FixedClock(NOW))
    after = TripScheduleProjection.objects.get(trip_id=trip_id)
    assert (after.operational_status, after.disruption_version, after.status_updated_at) == (
        "CANCELLED",
        3,
        before.status_updated_at,
    )
    assert not InboxEvent.objects.filter(event_id=json.loads(conflicting)["eventId"]).exists()


def test_cross_disruption_core_outage_rolls_back_inbox_and_preserves_state() -> None:
    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    handle_event_message(trip_event(trip_id, uuid.uuid4(), 2, "CANCELLED"), clock=_FixedClock(NOW))
    conflicting = trip_event(trip_id, uuid.uuid4(), 1, "ON_TIME")
    client = Mock()
    client.fetch_line_trips.side_effect = CoreDependencyUnavailableError("controlled core outage")
    with pytest.raises(CoreDependencyUnavailableError):
        handle_event_message(conflicting, clock=_FixedClock(NOW), core_client=client)
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"
    assert not InboxEvent.objects.filter(event_id=json.loads(conflicting)["eventId"]).exists()


def test_new_schedule_snapshot_preserves_accumulated_late_activity() -> None:
    stop, trip_id, _ = _setup_shared_stop_trips(NOW)
    event = _validated_envelope_bytes(uuid.uuid4(), stop, NOW + timedelta(minutes=1))
    handle_event_message(event, clock=_FixedClock(NOW + timedelta(hours=1)))
    projection = TripScheduleProjection.objects.get(trip_id=trip_id)
    estimate = services.recalculate_trip_occupancy_estimate(trip_id, NOW.date(), clock=_FixedClock(NOW))
    assert str(estimate.estimated_boardings) == "0.7500"
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=projection.line_id,
            service_date=projection.service_date,
            version=2,
            public_identifier=projection.public_identifier,
        ),
        clock=_FixedClock(NOW),
    )
    estimate.refresh_from_db()
    assert str(estimate.estimated_boardings) == "0.7500"
    assert handle_event_message(event, clock=_FixedClock(NOW + timedelta(days=1)))["status"] == "DUPLICATE"


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_concurrent_same_disruption_versions_converge_on_postgresql() -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires real PostgreSQL locking")
    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    disruption = uuid.uuid4()
    handle_event_message(trip_event(trip_id, disruption, 1, "ON_TIME"), clock=_FixedClock(NOW))
    events = [trip_event(trip_id, disruption, 2, "CANCELLED"), trip_event(trip_id, disruption, 3, "ON_TIME")]
    start = Barrier(2, timeout=15)

    def consume(event: str) -> dict[str, Any]:
        connections.close_all()
        try:
            start.wait()
            return handle_event_message(event, clock=_FixedClock(NOW))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(consume, event) for event in events]
        for future in futures:
            future.result(timeout=30)
    projection = TripScheduleProjection.objects.get(trip_id=trip_id)
    assert (projection.disruption_version, projection.operational_status) == (3, "ON_TIME")
    assert InboxEvent.objects.count() == 3


def core_snapshot(trip_id: uuid.UUID, status: str) -> CoreTripPayload:
    from occupancy.clients import CoreStopTimePayload, CoreTripPayload

    projection = TripScheduleProjection.objects.get(trip_id=trip_id)
    return CoreTripPayload(
        trip_id,
        projection.line_id,
        projection.line_code,
        projection.route_pattern_id,
        projection.service_date,
        projection.public_identifier,
        status,
        None,
        projection.version,
        tuple(
            CoreStopTimePayload(row.stop_id, row.position, row.scheduled_departure_at, row.effective_departure_at)
            for row in projection.stop_projections.all()
        ),
    )


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_authoritative_read_lock_prevents_stale_response_overwriting_newer_confirmation() -> None:
    import time
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from threading import Event

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires real PostgreSQL row-lock observation")
    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    handle_event_message(trip_event(trip_id, uuid.uuid4(), 1, "CANCELLED"), clock=_FixedClock(NOW))
    old_snapshot, new_snapshot = core_snapshot(trip_id, "ON_TIME"), core_snapshot(trip_id, "CANCELLED")
    old_read, release_old, new_read, release_new = Event(), Event(), Event(), Event()
    pid = Queue()

    def fetch_old(*args: Any, **kwargs: Any) -> list[CoreTripPayload]:
        old_read.set()
        assert release_old.wait(15)
        return [old_snapshot]

    def fetch_new(*args: Any, **kwargs: Any) -> list[CoreTripPayload]:
        new_read.set()
        assert release_new.wait(15)
        return [new_snapshot]

    def consume(event: str, client: Mock, report_pid: bool = False) -> dict[str, Any]:
        connections.close_all()
        try:
            if report_pid:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid.put(cursor.fetchone()[0])
            return handle_event_message(event, clock=_FixedClock(NOW), core_client=client)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(consume, trip_event(trip_id, uuid.uuid4(), 1, "ON_TIME"), Mock(fetch_line_trips=fetch_old))
        assert old_read.wait(15)
        second = pool.submit(
            consume, trip_event(trip_id, uuid.uuid4(), 1, "CANCELLED"), Mock(fetch_line_trips=fetch_new), True
        )
        backend = pid.get(timeout=15)
        try:
            deadline = time.monotonic() + 10
            locked = False
            while time.monotonic() < deadline:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [backend])
                    row = cursor.fetchone()
                if row and row[0] == "Lock":
                    locked = True
                    break
                time.sleep(0.01)
            assert locked and not new_read.is_set()
            assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"
            release_old.set()
            first.result(timeout=15)
            assert new_read.wait(15)
            assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "ON_TIME"
            release_new.set()
            second.result(timeout=15)
        finally:
            release_old.set()
            release_new.set()
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"


def test_cross_disruption_recovery_and_retirement_cannot_be_resurrected_by_stale_event() -> None:
    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    handle_event_message(trip_event(trip_id, uuid.uuid4(), 1, "CANCELLED"), clock=_FixedClock(NOW))
    event = trip_event(trip_id, uuid.uuid4(), 1, "ON_TIME")
    client = Mock()
    client.fetch_line_trips.side_effect = CoreDependencyUnavailableError("controlled core outage")
    with pytest.raises(CoreDependencyUnavailableError):
        handle_event_message(event, clock=_FixedClock(NOW), core_client=client)
    client.fetch_line_trips.side_effect = None
    client.fetch_line_trips.return_value = []
    assert handle_event_message(event, clock=_FixedClock(NOW), core_client=client)["applied"]
    assert handle_event_message(event, clock=_FixedClock(NOW), core_client=client)["status"] == "DUPLICATE"
    assert handle_event_message(
        trip_event(trip_id, uuid.uuid4(), 7, "ON_TIME"), clock=_FixedClock(NOW), core_client=client
    )["applied"]
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_real_broker_validations_and_operational_snapshots_replay_after_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pathlib import Path

    import pika
    from jsonschema import Draft202012Validator, FormatChecker

    from occupancy.events.consumer import OccupancyEventConsumer
    from occupancy.models import BoardingObservation, OccupancyEstimate

    stop, trip_id, other_trip = _setup_shared_stop_trips(NOW)
    queue = f"met93.occupancy.{uuid.uuid4().hex}"
    activity = [_validated_envelope_bytes(uuid.uuid4(), stop, NOW + timedelta(minutes=m)) for m in (5, 1, 1)]
    schema = json.loads(
        (Path(__file__).resolve().parents[4] / "contracts/events/ticket-validated.v1.schema.json").read_text()
    )
    for raw in activity:
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(raw))
    disruption = uuid.uuid4()
    snapshots = [
        trip_event(trip_id, disruption, 3, "CANCELLED").encode(),
        trip_event(trip_id, disruption, 1, "ON_TIME").encode(),
    ]
    consumer = OccupancyEventConsumer(queue=queue, dlq=f"{queue}.dlq")
    acknowledgements = []

    def connect() -> None:
        consumer.setup_topology()
        original = consumer.channel.basic_ack

        def ack(*args: Any, **kwargs: Any) -> Any:
            acknowledgements.append(kwargs["delivery_tag"])
            return original(*args, **kwargs)

        monkeypatch.setattr(consumer.channel, "basic_ack", ack)

    def publish(messages: list[bytes]) -> None:
        for raw in messages:
            kind = json.loads(raw)["type"]
            key = (
                "ticketing.ticket.validated"
                if kind == "TicketValidated"
                else "core.trip." + ("cancelled" if kind == "TripCancelled" else "restored")
            )
            consumer.channel.basic_publish(
                exchange=consumer.exchange,
                routing_key=key,
                body=raw,
                mandatory=True,
                properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
            )

    try:
        connect()
        publish([activity[0]])
        assert consumer.drain_available(20) == 1
        assert BoardingObservation.objects.count() == 1
        consumer.close()
        consumer = OccupancyEventConsumer(queue=queue, dlq=f"{queue}.dlq")
        connect()
        publish([activity[1], activity[2], activity[0]])
        assert consumer.drain_available(20) == 3
        assert BoardingObservation.objects.count() == 3
        assert str(OccupancyEstimate.objects.get(trip_id=trip_id).estimated_boardings) == "2.2500"
        publish(snapshots)
        assert consumer.drain_available(20) == 2
        assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"
        publish(list(reversed(activity + snapshots)) * 2)
        assert consumer.drain_available(30) == 10
        assert BoardingObservation.objects.count() == 3 and InboxEvent.objects.count() == 5
        assert str(OccupancyEstimate.objects.get(trip_id=trip_id).estimated_boardings) == "2.2500"
        assert str(OccupancyEstimate.objects.get(trip_id=other_trip).estimated_boardings) == "0.7500"
        assert len(acknowledgements) == 16
        assert consumer.channel.queue_declare(queue=queue, passive=True).method.message_count == 0
        import time
        from functools import partial

        outage_client = Mock()
        outage_client.fetch_line_trips.side_effect = CoreDependencyUnavailableError("controlled core outage")
        consumer.message_handler = partial(handle_event_message, core_client=outage_client, clock=_FixedClock(NOW))
        conflict = trip_event(trip_id, uuid.uuid4(), 1, "ON_TIME").encode()
        publish([conflict])
        assert consumer.drain_available(20) == 0
        assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"
        assert not InboxEvent.objects.filter(event_id=json.loads(conflict)["eventId"]).exists()
        outage_client.fetch_line_trips.side_effect = None
        outage_client.fetch_line_trips.return_value = [core_snapshot(trip_id, "ON_TIME")]
        deadline = time.monotonic() + 10
        recovered = 0
        while time.monotonic() < deadline and not recovered:
            recovered += consumer.drain_available(20)
            if not recovered:
                time.sleep(0.01)
        assert recovered == 1
        assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "ON_TIME"
        assert InboxEvent.objects.count() == 6 and BoardingObservation.objects.count() == 3
        assert len(acknowledgements) == 18  # Original transfer acknowledged only after confirmed retry publish.
        assert consumer.channel.queue_declare(queue=f"{queue}.dlq", passive=True).method.message_count == 0
    finally:
        if consumer.channel is not None and consumer.channel.is_open:
            for name in (queue, f"{queue}.dlq", *(f"{queue}.retry.{n}" for n in (1, 2, 3))):
                consumer.channel.queue_delete(queue=name)
        consumer.close()


def test_schedule_invalidations_reorder_replay_and_recover_without_erasing_activity() -> None:
    from dataclasses import replace

    from metro_common.events import ScheduleChangedV1

    from occupancy.models import OccupancyEstimate

    stop, trip_id, _ = _setup_shared_stop_trips(NOW)
    projection = TripScheduleProjection.objects.get(trip_id=trip_id)
    activity = _validated_envelope_bytes(uuid.uuid4(), stop, NOW + timedelta(minutes=1))
    handle_event_message(activity, clock=_FixedClock(NOW))
    canonical = replace(core_snapshot(trip_id, "CANCELLED"), version=3)
    client = Mock()
    client.fetch_line_trips.return_value = [canonical]
    schedule_id = uuid.uuid4()

    def invalidation(version: int) -> str:
        payload = ScheduleChangedV1(
            entity_id=str(projection.line_id),
            schedule_id=schedule_id,
            action="PUBLISHED",
            status="PUBLISHED",
            revision=version,
            version=version,
            title="Controlled invalidation",
            line_id=str(projection.line_id),
        )
        return EventEnvelope(
            event_id=uuid.uuid4(),
            type=payload.TYPE,
            version=1,
            producer="core-backend",
            occurred_at=NOW,
            correlation_id="met93-schedule",
            payload=payload.model_dump(mode="json", by_alias=True),
        ).model_dump_json(by_alias=True)

    newer, older = invalidation(3), invalidation(1)
    for event in (newer, older):
        assert handle_event_message(event, clock=_FixedClock(NOW), core_client=client)["synced"]
        current = TripScheduleProjection.objects.get(trip_id=trip_id)
        assert (current.version, current.operational_status) == (3, "CANCELLED")
        assert str(OccupancyEstimate.objects.get(trip_id=trip_id).estimated_boardings) == "0.7500"
    assert client.fetch_line_trips.call_count == 2
    for event in (older, newer, older):
        assert handle_event_message(event, clock=_FixedClock(NOW), core_client=client)["status"] == "DUPLICATE"
    assert client.fetch_line_trips.call_count == 2
    pending = invalidation(4)
    client.fetch_line_trips.side_effect = CoreDependencyUnavailableError("controlled core outage")
    with pytest.raises(CoreDependencyUnavailableError):
        handle_event_message(pending, clock=_FixedClock(NOW), core_client=client)
    assert not InboxEvent.objects.filter(event_id=json.loads(pending)["eventId"]).exists()
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"
    client.fetch_line_trips.side_effect = None
    client.fetch_line_trips.return_value = [replace(canonical, version=4, operational_status="ON_TIME")]
    assert handle_event_message(pending, clock=_FixedClock(NOW), core_client=client)["synced"]
    assert TripScheduleProjection.objects.get(trip_id=trip_id).version == 4
    assert str(OccupancyEstimate.objects.get(trip_id=trip_id).estimated_boardings) == "0.7500"
    assert InboxEvent.objects.count() == 4


def test_unknown_trip_projection_stays_pending_without_processed_inbox() -> None:
    event = trip_event(uuid.uuid4(), uuid.uuid4(), 1, "CANCELLED")
    with pytest.raises(CoreDependencyUnavailableError):
        handle_event_message(event, clock=_FixedClock(NOW))
    assert not InboxEvent.objects.filter(event_id=json.loads(event)["eventId"]).exists()


def test_first_event_after_upgrade_reconciles_preexisting_projection_without_guard() -> None:
    from occupancy.models import LineProjectionLock

    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    projection = TripScheduleProjection.objects.get(trip_id=trip_id)
    LineProjectionLock.objects.filter(line_id=projection.line_id, service_date=projection.service_date).delete()
    client = Mock()
    client.fetch_line_trips.return_value = [core_snapshot(trip_id, "ON_TIME")]
    event = trip_event(trip_id, uuid.uuid4(), 1, "CANCELLED")
    assert handle_event_message(event, clock=_FixedClock(NOW), core_client=client)["applied"]
    assert client.fetch_line_trips.call_count == 1
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "ON_TIME"
    assert LineProjectionLock.objects.get(line_id=projection.line_id).requires_reconciliation


def test_restoration_after_disruption_ends_reconciles_future_cancelled_trip() -> None:
    _, trip_id, _ = _setup_shared_stop_trips(NOW)
    disruption = uuid.uuid4()
    handle_event_message(trip_event(trip_id, disruption, 1, "CANCELLED"), clock=_FixedClock(NOW))
    restored = json.loads(trip_event(trip_id, disruption, 2, "ON_TIME"))
    restored["payload"]["effectiveTo"] = NOW.isoformat()  # Closed before the trip's upcoming departure.
    TripRestoredV1.model_validate(restored["payload"])
    client = Mock()
    client.fetch_line_trips.side_effect = CoreDependencyUnavailableError("controlled core outage")
    with pytest.raises(CoreDependencyUnavailableError):
        handle_event_message(json.dumps(restored), clock=_FixedClock(NOW), core_client=client)
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "CANCELLED"
    assert not InboxEvent.objects.filter(event_id=restored["eventId"]).exists()
    client.fetch_line_trips.side_effect = None
    client.fetch_line_trips.return_value = [core_snapshot(trip_id, "ON_TIME")]
    result = handle_event_message(json.dumps(restored), clock=_FixedClock(NOW), core_client=client)
    assert result["applied"] is True
    assert client.fetch_line_trips.call_count == 2
    assert TripScheduleProjection.objects.get(trip_id=trip_id).operational_status == "ON_TIME"
