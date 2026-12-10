import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from django.core.management import call_command
from django.db import OperationalError, close_old_connections, connection

from common.http import ServiceHttpClient
from occupancy import services
from occupancy.clients import CoreScheduleClient
from occupancy.events import consumer as consumer_module
from occupancy.events.consumer import OccupancyEventConsumer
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
    TripStopProjection,
)

pytestmark = [pytest.mark.django_db]


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _register_trip(
    *,
    trip_id: uuid.UUID | None = None,
    line_id: uuid.UUID,
    line_code: str,
    stop_id: uuid.UUID,
    departure_at: datetime,
    now: datetime,
    capacity: int = 50,
    operational_status: str = OperationalStatus.ON_TIME,
    route_pattern_id: uuid.UUID | None = None,
    version: int = 2,
) -> uuid.UUID:
    resolved_trip_id = trip_id or uuid.uuid4()
    service_date = departure_at.date()
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=resolved_trip_id,
            line_id=line_id,
            line_code=line_code,
            route_pattern_id=route_pattern_id,
            service_date=service_date,
            public_identifier=f"{line_code}-{departure_at.strftime('%H%M')}",
            operational_status=operational_status,
            version=version,
            stops=[
                services.TripStopProjectionInput(
                    stop_id=stop_id,
                    position=1,
                    scheduled_departure_at=departure_at,
                    effective_departure_at=departure_at,
                )
            ],
        ),
        clock=_FixedClock(now),
    )
    TripCapacity.objects.create(
        trip_id=resolved_trip_id,
        service_date=service_date,
        capacity=capacity,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )
    services.recalculate_trip_occupancy_estimate(resolved_trip_id, service_date, clock=_FixedClock(now))
    return resolved_trip_id


@pytest.mark.req("FR-051")
def test_single_line_stop_attributes_full_boarding_to_next_departure() -> None:
    now = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()
    line_id = uuid.uuid4()

    trip_earlier = _register_trip(
        line_id=line_id,
        line_code="L1",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=10),
        now=now,
    )
    trip_later = _register_trip(
        line_id=line_id,
        line_code="L1",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=40),
        now=now,
    )

    result = services.attribute_boarding_event(
        services.BoardingEventInput(
            event_id=uuid.uuid4(),
            stop_id=stop_id,
            validated_at=now,
        ),
        clock=_FixedClock(now),
    )

    assert result.attributed is True
    assert result.allocation_mode == BoardingObservation.AllocationMode.EQUAL_SHARE
    assert result.attributions == [(trip_earlier, Decimal("1.000000"))]

    est_early = OccupancyEstimate.objects.get(trip_id=trip_earlier)
    est_late = OccupancyEstimate.objects.get(trip_id=trip_later)
    assert est_early.estimated_boardings == Decimal("1.0000")
    assert est_early.estimated_available_capacity == 49
    assert est_early.completeness == OccupancyEstimate.Completeness.COMPLETE
    assert est_late.estimated_boardings is None
    assert est_late.completeness == OccupancyEstimate.Completeness.NO_BOARDING_DATA


@pytest.mark.req("FR-051")
def test_shared_stop_splits_line_historical_demand_weight_across_multiple_patterns_and_conserves_one() -> None:
    now = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()
    line_a = uuid.uuid4()
    line_b = uuid.uuid4()
    pattern_a1 = uuid.uuid4()
    pattern_a2 = uuid.uuid4()
    pattern_b1 = uuid.uuid4()

    # Line A has TWO active route patterns at stop_id; Line B has ONE.
    trip_a1 = _register_trip(
        line_id=line_a,
        line_code="LA",
        route_pattern_id=pattern_a1,
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=6),
        now=now,
    )
    trip_a2 = _register_trip(
        line_id=line_a,
        line_code="LA",
        route_pattern_id=pattern_a2,
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=9),
        now=now,
    )
    trip_b = _register_trip(
        line_id=line_b,
        line_code="LB",
        route_pattern_id=pattern_b1,
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=12),
        now=now,
    )
    HistoricalDemandWeight.objects.create(
        stop_id=stop_id,
        line_id=line_a,
        window_start_hour=8,
        window_end_hour=12,
        weight=Decimal("3.0000"),
    )
    HistoricalDemandWeight.objects.create(
        stop_id=stop_id,
        line_id=line_b,
        window_start_hour=8,
        window_end_hour=12,
        weight=Decimal("1.0000"),
    )

    result = services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_id, validated_at=now),
        clock=_FixedClock(now),
    )

    assert result.attributed is True
    assert result.allocation_mode == BoardingObservation.AllocationMode.HISTORICAL_DEMAND
    shares = dict(result.attributions)
    # Line A total must be 3/(3+1) = 0.75 (0.375 per pattern), Line B = 0.25!
    assert shares[trip_a1] == Decimal("0.375000")
    assert shares[trip_a2] == Decimal("0.375000")
    assert shares[trip_a1] + shares[trip_a2] == Decimal("0.750000")
    assert shares[trip_b] == Decimal("0.250000")
    assert sum(shares.values()) == Decimal("1.000000")


@pytest.mark.req("FR-051")
def test_refresh_historical_demand_weights_derives_weights_from_recorded_attributions() -> None:
    now = datetime(2026, 12, 7, 9, 15, tzinfo=UTC)
    stop_id = uuid.uuid4()
    line_a = uuid.uuid4()
    line_b = uuid.uuid4()

    # Cold-start: 3 single-line taps on Line A and 1 single-line tap on Line B during hour 09 UTC.
    for idx in range(3):
        t_a = _register_trip(
            line_id=line_a,
            line_code="LA",
            stop_id=stop_id,
            departure_at=now + timedelta(minutes=2 + idx),
            now=now,
        )
        services.attribute_boarding_event(
            services.BoardingEventInput(
                event_id=uuid.uuid4(),
                stop_id=stop_id,
                validated_at=now + timedelta(minutes=2 + idx),
            ),
            clock=_FixedClock(now),
        )
        assert OccupancyEstimate.objects.get(trip_id=t_a).estimated_boardings is not None

    later_in_hour = now + timedelta(minutes=20)
    _register_trip(
        line_id=line_b,
        line_code="LB",
        stop_id=stop_id,
        departure_at=later_in_hour + timedelta(minutes=5),
        now=later_in_hour,
    )
    services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_id, validated_at=later_in_hour),
        clock=_FixedClock(later_in_hour),
    )

    out = StringIO()
    call_command("refresh_historical_demand_weights", stdout=out)
    assert "Updated 2 historical demand weight bucket(s)." in out.getvalue()

    w_a = HistoricalDemandWeight.objects.get(stop_id=stop_id, line_id=line_a, window_start_hour=9, window_end_hour=10)
    w_b = HistoricalDemandWeight.objects.get(stop_id=stop_id, line_id=line_b, window_start_hour=9, window_end_hour=10)
    assert w_a.weight == Decimal("3.0000")
    assert w_b.weight == Decimal("1.0000")


@pytest.mark.req("FR-051")
def test_shared_stop_without_history_falls_back_to_equal_share_with_conservation() -> None:
    now = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()

    trips = [
        _register_trip(
            line_id=uuid.uuid4(),
            line_code=f"L{idx}",
            stop_id=stop_id,
            departure_at=now + timedelta(minutes=5 + idx),
            now=now,
        )
        for idx in range(3)
    ]

    result = services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_id, validated_at=now),
        clock=_FixedClock(now),
    )

    assert result.attributed is True
    assert result.allocation_mode == BoardingObservation.AllocationMode.EQUAL_SHARE
    shares = dict(result.attributions)
    assert set(shares.keys()) == set(trips)
    assert sum(shares.values()) == Decimal("1.000000")


@pytest.mark.req("FR-051")
def test_departure_boundaries_exclude_cancelled_past_and_out_of_window_trips() -> None:
    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()
    line_past = uuid.uuid4()
    line_exact = uuid.uuid4()
    line_cancelled = uuid.uuid4()
    line_outside_window = uuid.uuid4()

    trip_past = _register_trip(
        line_id=line_past,
        line_code="LP",
        stop_id=stop_id,
        departure_at=now - timedelta(seconds=1),
        now=now,
    )
    trip_next_after_past = _register_trip(
        line_id=line_past,
        line_code="LP",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=15),
        now=now,
    )
    trip_exact_boundary = _register_trip(
        line_id=line_exact,
        line_code="LE",
        stop_id=stop_id,
        departure_at=now,
        now=now,
    )
    trip_cancelled = _register_trip(
        line_id=line_cancelled,
        line_code="LC",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=5),
        now=now,
        operational_status=OperationalStatus.CANCELLED,
    )
    trip_outside = _register_trip(
        line_id=line_outside_window,
        line_code="LO",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=61),
        now=now,
    )

    result = services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_id, validated_at=now),
        clock=_FixedClock(now),
    )

    matched_ids = {trip_id for trip_id, _ in result.attributions}
    assert matched_ids == {trip_next_after_past, trip_exact_boundary}
    assert trip_past not in matched_ids
    assert trip_cancelled not in matched_ids
    assert trip_outside not in matched_ids

    empty_stop = uuid.uuid4()
    unmatched = services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=empty_stop, validated_at=now),
        clock=_FixedClock(now),
    )
    assert unmatched.attributed is False
    assert unmatched.allocation_mode == BoardingObservation.AllocationMode.UNATTRIBUTED
    assert unmatched.attributions == []


@pytest.mark.req("FR-051")
@pytest.mark.req("NFR-014")
@pytest.mark.req("NFR-022")
def test_trip_events_apply_delay_minutes_date_scope_version_ordering_and_atomic_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()
    line_id = uuid.uuid4()
    disruption_id = uuid.uuid4()

    # Trip scheduled at 10:00Z on 2026-12-07 with schedule snapshot version 2.
    trip_id = _register_trip(
        line_id=line_id,
        line_code="LD",
        stop_id=stop_id,
        departure_at=base,
        now=base - timedelta(minutes=10),
        version=2,
    )

    def _trip_msg(
        *,
        event_id: uuid.UUID,
        event_type: str,
        status: str,
        disruption_ver: int,
        occurred_at: datetime,
        effective_from: datetime,
        effective_to: datetime | None = None,
        delay_minutes: int | None = None,
    ) -> bytes:
        return json.dumps(
            {
                "eventId": str(event_id),
                "type": event_type,
                "version": 1,
                "producer": "core-backend",
                "occurredAt": occurred_at.isoformat(),
                "correlationId": "corr-trip",
                "payload": {
                    "entityId": str(trip_id),
                    "tripId": str(trip_id),
                    "publicIdentifier": "LD-1000",
                    "disruptionId": str(disruption_id),
                    "disruptionVersion": disruption_ver,
                    "operationalStatus": status,
                    "delayMinutes": delay_minutes,
                    "effectiveFrom": effective_from.isoformat(),
                    "effectiveTo": effective_to.isoformat() if effective_to else None,
                    "title": "Operational change",
                    "description": "Test",
                    "lineId": str(line_id),
                    "stopIds": [str(stop_id)],
                },
            }
        ).encode("utf-8")

    # 1. Tomorrow's disruption (effectiveFrom = 2026-12-08) must NOT cancel today's 2026-12-07 trip.
    tomorrow = base + timedelta(days=1)
    handle_event_message(
        _trip_msg(
            event_id=uuid.uuid4(),
            event_type="TripCancelled",
            status="CANCELLED",
            disruption_ver=1,
            occurred_at=base - timedelta(minutes=5),
            effective_from=tomorrow,
            effective_to=tomorrow + timedelta(hours=2),
        ),
        clock=_FixedClock(base),
    )
    proj = TripScheduleProjection.objects.get(trip_id=trip_id)
    assert proj.operational_status == OperationalStatus.ON_TIME

    # 2. Atomic rollback: if estimate recalculation fails during TripDelayed, InboxEvent is NOT committed,
    #    so redelivery applies the 15-minute delay cleanly.
    delay_event_id = uuid.uuid4()
    orig_recalc = services.recalculate_trip_occupancy_estimate

    def _boom(*_args: object, **_kwargs: object) -> OccupancyEstimate:
        raise RuntimeError("transient db error during trip event")

    monkeypatch.setattr(services, "recalculate_trip_occupancy_estimate", _boom)
    with pytest.raises(RuntimeError, match="transient db error"):
        handle_event_message(
            _trip_msg(
                event_id=delay_event_id,
                event_type="TripDelayed",
                status="DELAYED",
                disruption_ver=2,
                occurred_at=base - timedelta(minutes=4),
                effective_from=base - timedelta(hours=1),
                effective_to=base + timedelta(hours=1),
                delay_minutes=15,
            ),
            clock=_FixedClock(base),
        )
    assert InboxEvent.objects.filter(event_id=delay_event_id).count() == 0

    monkeypatch.setattr(services, "recalculate_trip_occupancy_estimate", orig_recalc)
    redelivered = handle_event_message(
        _trip_msg(
            event_id=delay_event_id,
            event_type="TripDelayed",
            status="DELAYED",
            disruption_ver=2,
            occurred_at=base - timedelta(minutes=4),
            effective_from=base - timedelta(hours=1),
            effective_to=base + timedelta(hours=1),
            delay_minutes=15,
        ),
        clock=_FixedClock(base),
    )
    assert redelivered["status"] == "PROCESSED"
    proj.refresh_from_db()
    assert proj.operational_status == OperationalStatus.DELAYED
    assert proj.delay_minutes == 15
    # Schedule snapshot version stays 2 so later schedule snapshots are not rejected!
    assert proj.version == 2
    stop_proj = TripStopProjection.objects.get(trip=proj)
    assert stop_proj.effective_departure_at == base + timedelta(minutes=15)

    # A tap-in at 10:05Z (5 min after scheduled 10:00Z, 10 min before delayed 10:15Z) NOW matches the delayed trip!
    tap_at_1005 = base + timedelta(minutes=5)
    attr_res = services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_id, validated_at=tap_at_1005),
        clock=_FixedClock(tap_at_1005),
    )
    assert attr_res.attributions == [(trip_id, Decimal("1.000000"))]

    # 3. Out-of-order older TripCancelled (disruptionVersion=1) after version=2 is ignored!
    handle_event_message(
        _trip_msg(
            event_id=uuid.uuid4(),
            event_type="TripCancelled",
            status="CANCELLED",
            disruption_ver=1,
            occurred_at=base - timedelta(minutes=6),
            effective_from=base - timedelta(hours=1),
            effective_to=base + timedelta(hours=1),
        ),
        clock=_FixedClock(base),
    )
    proj.refresh_from_db()
    assert proj.operational_status == OperationalStatus.DELAYED


@pytest.mark.req("FR-051")
def test_schedule_changed_event_ingests_updated_line_schedule_from_core() -> None:
    now = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    line_id = uuid.uuid4()
    trip_id = uuid.uuid4()
    stop_id = uuid.uuid4()

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/api/core/v1/lines/{line_id}/schedule":
            return httpx.Response(
                200,
                json={
                    "lineId": str(line_id),
                    "lineCode": "L7",
                    "lineName": "Line 7",
                    "serviceDate": "2026-12-07",
                    "schedule": {"id": str(uuid.uuid4()), "version": 4, "revision": 1},
                    "variant": {"id": str(uuid.uuid4()), "code": "WEEKDAY", "version": 1},
                    "trips": [
                        {
                            "id": str(trip_id),
                            "publicIdentifier": "L7-0920",
                            "patternId": str(uuid.uuid4()),
                            "directionLabel": "Inbound",
                            "startTime": "09:20:00",
                            "operationalStatus": "ON_TIME",
                            "delayMinutes": None,
                            "stopTimes": [
                                {
                                    "id": str(uuid.uuid4()),
                                    "position": 1,
                                    "stopId": str(stop_id),
                                    "scheduledDepartureAt": "2026-12-07T09:20:00Z",
                                    "expectedDepartureAt": "2026-12-07T09:20:00Z",
                                }
                            ],
                        }
                    ],
                },
            )
        return httpx.Response(404)

    core_client = CoreScheduleClient(
        http_client=ServiceHttpClient("http://core-backend:8000", transport=httpx.MockTransport(_handler))
    )
    sched_msg = json.dumps(
        {
            "eventId": str(uuid.uuid4()),
            "type": "ScheduleChanged",
            "version": 1,
            "producer": "core-backend",
            "occurredAt": now.isoformat(),
            "correlationId": "corr-sched",
            "payload": {
                "entityId": str(line_id),
                "scheduleId": str(uuid.uuid4()),
                "action": "PUBLISHED",
                "status": "PUBLISHED",
                "revision": 1,
                "version": 4,
                "title": "Schedule published",
                "lineId": str(line_id),
                "stopIds": [str(stop_id)],
                "tripIds": [str(trip_id)],
            },
        }
    ).encode("utf-8")

    outcome = handle_event_message(sched_msg, clock=_FixedClock(now), core_client=core_client)
    assert outcome["status"] == "PROCESSED"
    assert outcome["synced"] is True
    assert TripScheduleProjection.objects.filter(trip_id=trip_id, version=4).exists()

    # Now a TicketValidated event at stop_id attributes directly to the ingested trip!
    val_msg = json.dumps(
        {
            "eventId": str(uuid.uuid4()),
            "type": "TicketValidated",
            "version": 1,
            "producer": "ticketing-service",
            "occurredAt": now.isoformat(),
            "correlationId": "corr-val",
            "payload": {
                "validationId": str(uuid.uuid4()),
                "validatorId": str(uuid.uuid4()),
                "stopId": str(stop_id),
                "validatedAt": now.isoformat(),
            },
        }
    ).encode("utf-8")
    val_out = handle_event_message(val_msg, clock=_FixedClock(now))
    assert val_out["status"] == "PROCESSED"
    assert OccupancyEstimate.objects.get(trip_id=trip_id).estimated_boardings == Decimal("1.0000")


# Use transaction=True because _process_delivery() calls close_old_connections(), which closes
# Django's outer non-autocommit TestCase transaction connection on PostgreSQL.
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-051")
@pytest.mark.req("NFR-016")
def test_consumer_routes_transient_failures_through_bounded_retries_then_dlq_and_supports_continuous_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()
    trip_id = _register_trip(
        line_id=uuid.uuid4(),
        line_code="L9",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=10),
        now=now,
    )
    event_id = uuid.uuid4()
    valid_body = json.dumps(
        {
            "eventId": str(event_id),
            "type": "TicketValidated",
            "version": 1,
            "producer": "ticketing-service",
            "occurredAt": now.isoformat(),
            "correlationId": "corr-e2e-occ",
            "payload": {
                "validationId": str(uuid.uuid4()),
                "validatorId": str(uuid.uuid4()),
                "stopId": str(stop_id),
                "validatedAt": now.isoformat(),
            },
        }
    ).encode("utf-8")

    channel = MagicMock()
    channel.basic_publish.return_value = True
    m1 = MagicMock(delivery_tag=1)
    m2 = MagicMock(delivery_tag=2)
    p_attempt_0 = MagicMock(
        headers=None, content_type="application/json", message_id="m1", correlation_id="c1", type="T"
    )
    p_attempt_2 = MagicMock(
        headers={"x-retry-count": 2},
        content_type="application/json",
        message_id="m1",
        correlation_id="c1",
        type="T",
    )
    m3 = MagicMock(delivery_tag=3)
    m4 = MagicMock(delivery_tag=4)
    channel.basic_get.side_effect = [
        (m1, p_attempt_0, valid_body),  # transient error #1 -> published to retry.1 + acked
        (m2, p_attempt_2, valid_body),  # transient error after max retries (2) -> nacked requeue=False (DLQ)
        (m3, p_attempt_0, valid_body),  # succeeds -> acked
        (m4, p_attempt_0, valid_body),  # duplicate redelivery -> acked without double count
        (None, None, None),
    ]

    calls = {"n": 0}

    def _flaky_handler(raw: bytes | str) -> dict[str, object]:
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("transient db blip")
        return handle_event_message(raw, clock=_FixedClock(now))

    consumer = OccupancyEventConsumer(
        connection=MagicMock(is_closed=False),
        channel=channel,
        retry_delays_ms=(100, 500),
        message_handler=_flaky_handler,
    )
    processed = consumer.drain_available(max_messages=10)

    assert processed == 2
    # DLQ bound to self.dlq (not '#')
    channel.queue_bind.assert_any_call(
        queue="occupancy-service.events.dlq",
        exchange="metro.events.dlx",
        routing_key="occupancy-service.events.dlq",
    )
    # Delivery 1 republished to retry.1 and acked. Delivery 2 exhausted retries: since MET-95 (NFR-016) it is
    # republished to the DLQ with its error context on the confirm-mode channel, then acked (never nacked/lost).
    publishes = [c.kwargs for c in channel.basic_publish.call_args_list]
    assert [p["routing_key"] for p in publishes] == ["occupancy-service.events.retry.1", "occupancy-service.events.dlq"]
    assert publishes[1]["exchange"] == "metro.events.dlx"
    assert publishes[1]["body"] == valid_body
    assert publishes[1]["mandatory"] is True
    dead_headers = publishes[1]["properties"].headers
    assert dead_headers["x-failure-error-type"] == "RuntimeError"
    assert dead_headers["x-failure-error-message"] == "transient db blip"
    assert dead_headers["x-failure-retries"] == 2
    channel.basic_ack.assert_any_call(delivery_tag=1)
    channel.basic_ack.assert_any_call(delivery_tag=2)
    channel.basic_nack.assert_not_called()
    channel.basic_ack.assert_any_call(delivery_tag=3)
    channel.basic_ack.assert_any_call(delivery_tag=4)
    assert OccupancyEstimate.objects.get(trip_id=trip_id).estimated_boardings == Decimal("1.0000")

    # Verify consume_occupancy_events management command runs start_consuming() continuously until stop signal.
    fake_consumer = Mock()
    stop_flag = Mock()
    stop_flag.is_set.side_effect = [False, True]
    monkeypatch.setattr(
        "occupancy.management.commands.consume_occupancy_events.OccupancyEventConsumer",
        lambda: fake_consumer,
    )
    monkeypatch.setattr(
        "occupancy.management.commands.consume_occupancy_events.threading.Event",
        lambda: stop_flag,
    )
    monkeypatch.setattr("occupancy.management.commands.consume_occupancy_events.signal.signal", Mock())
    call_command("consume_occupancy_events")
    fake_consumer.start_consuming.assert_called_once_with()
    fake_consumer.close.assert_called_once_with()


@pytest.mark.req("FR-050")
@pytest.mark.req("FR-051")
def test_recurring_trip_id_across_service_days_isolates_attributions_and_estimates() -> None:
    recurring_trip_id = uuid.uuid4()
    line_id = uuid.uuid4()
    stop_id = uuid.uuid4()

    for day_offset in range(5):
        service_day = date(2026, 12, 7) + timedelta(days=day_offset)
        departure_at = datetime(service_day.year, service_day.month, service_day.day, 9, 30, tzinfo=UTC)
        now = departure_at - timedelta(minutes=30)
        _register_trip(
            trip_id=recurring_trip_id,
            line_id=line_id,
            line_code="LR",
            stop_id=stop_id,
            departure_at=departure_at,
            now=now,
            capacity=50,
        )
        for tap_idx in range(12):
            tap_at = now + timedelta(minutes=tap_idx)
            result = services.attribute_boarding_event(
                services.BoardingEventInput(
                    event_id=uuid.uuid4(),
                    stop_id=stop_id,
                    validated_at=tap_at,
                ),
                clock=_FixedClock(tap_at),
            )
            assert result.attributions == [(recurring_trip_id, Decimal("1.000000"))]

        est = OccupancyEstimate.objects.get(trip_id=recurring_trip_id, service_date=service_day)
        assert est.estimated_boardings == Decimal("12.0000")
        assert est.estimated_available_capacity == 38
        assert est.completeness == OccupancyEstimate.Completeness.COMPLETE

    assert OccupancyEstimate.objects.filter(trip_id=recurring_trip_id).count() == 5
    assert BoardingAttribution.objects.filter(trip_id=recurring_trip_id).count() == 60
    day_5_est = OccupancyEstimate.objects.get(trip_id=recurring_trip_id, service_date=date(2026, 12, 11))
    assert day_5_est.estimated_boardings == Decimal("12.0000")
    assert day_5_est.estimated_available_capacity == 38
    assert day_5_est.completeness == OccupancyEstimate.Completeness.COMPLETE


@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-051")
@pytest.mark.req("NFR-016")
def test_consumer_closes_stale_db_connections_and_recovers_after_db_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    stop_id = uuid.uuid4()
    trip_id = _register_trip(
        line_id=uuid.uuid4(),
        line_code="LDB",
        stop_id=stop_id,
        departure_at=now + timedelta(minutes=15),
        now=now,
    )

    def _validated_body(event_id: uuid.UUID) -> bytes:
        return json.dumps(
            {
                "eventId": str(event_id),
                "type": "TicketValidated",
                "version": 1,
                "producer": "ticketing-service",
                "occurredAt": now.isoformat(),
                "correlationId": "corr-db-restart",
                "payload": {
                    "validationId": str(uuid.uuid4()),
                    "validatorId": str(uuid.uuid4()),
                    "stopId": str(stop_id),
                    "validatedAt": now.isoformat(),
                },
            }
        ).encode("utf-8")

    # Simulate an idle DB restart: close the underlying DB-API socket behind Django's back.
    connection.ensure_connection()
    assert connection.connection is not None
    connection.connection.close()

    close_calls = 0

    def _tracked_close_old_connections() -> None:
        nonlocal close_calls
        close_calls += 1
        close_old_connections()

    monkeypatch.setattr(consumer_module, "close_old_connections", _tracked_close_old_connections)

    event_1 = uuid.uuid4()
    event_2 = uuid.uuid4()
    channel = MagicMock()
    channel.basic_publish.return_value = True
    m1 = MagicMock(delivery_tag=1)
    m2 = MagicMock(delivery_tag=2)
    m3 = MagicMock(delivery_tag=3)
    p0 = MagicMock(headers=None, content_type="application/json", message_id="m1", correlation_id="c1", type="T")
    p1 = MagicMock(
        headers={"x-retry-count": 1},
        content_type="application/json",
        message_id="m2",
        correlation_id="c2",
        type="T",
    )
    channel.basic_get.side_effect = [
        (m1, p0, _validated_body(event_1)),  # recovers immediately from closed idle DB connection
        (m2, p0, _validated_body(event_2)),  # drops DB mid-delivery -> scheduled for retry
        (m3, p1, _validated_body(event_2)),  # retry recovers via close_old_connections()
        (None, None, None),
    ]

    mid_delivery_calls = {"n": 0}

    def _handler_with_mid_drop(raw: bytes | str) -> dict[str, object]:
        mid_delivery_calls["n"] += 1
        if mid_delivery_calls["n"] == 2:
            if connection.connection is not None:
                connection.connection.close()
            raise OperationalError("the connection is closed")
        return handle_event_message(raw, clock=_FixedClock(now))

    consumer = OccupancyEventConsumer(
        connection=MagicMock(is_closed=False),
        channel=channel,
        retry_delays_ms=(100, 500),
        message_handler=_handler_with_mid_drop,
    )
    processed = consumer.drain_available(max_messages=10)

    assert processed == 2
    assert close_calls >= 3
    assert channel.basic_nack.call_count == 0
    channel.basic_ack.assert_any_call(delivery_tag=1)
    channel.basic_ack.assert_any_call(delivery_tag=2)
    channel.basic_ack.assert_any_call(delivery_tag=3)
    est = OccupancyEstimate.objects.get(trip_id=trip_id, service_date=now.date())
    assert est.estimated_boardings == Decimal("2.0000")
    assert est.estimated_available_capacity == 48
