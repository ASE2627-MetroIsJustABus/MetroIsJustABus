"""Tests for stop departure boards ordered by expected time (FR-005)."""

import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from rest_framework.test import APIClient

from disruptions.models import Disruption
from disruptions.services import register_disruption
from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import ScheduledTrip, ScheduleVariant
from schedules.selectors import materialize_service_instant
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule


def _stop_departures_url(stop_id: uuid.UUID) -> str:
    """Build the public stop departures endpoint URL."""
    return f"/api/core/v1/stops/{stop_id}/departures"


def _create_line_with_pattern(
    *,
    line_code: str,
    stops: list[Stop],
    direction_label: str = "Outbound",
) -> tuple[Line, RoutePattern, list[uuid.UUID]]:
    """Create an active line with one published directional pattern for stops."""
    line = Line.objects.create(code=line_code, name=f"Line {line_code}")
    pattern = set_line_pattern_stops(
        line,
        direction_label=direction_label,
        stop_ids=[stop.id for stop in stops],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    return line, pattern, pattern_stop_ids


def _publish_single_day_trips(
    *,
    line: Line,
    service_date: date,
    trips_spec: list[tuple[str, RoutePattern, list[uuid.UUID], time, list[int]]],
    publish: bool = True,
) -> dict[str, ScheduledTrip]:
    """Create a weekly schedule for service_date's weekday with trips and optionally publish it."""
    schedule = create_schedule(
        line=line,
        name=f"{line.code} Schedule",
        valid_from=service_date,
        valid_to=service_date,
        variants=[
            VariantSpec(
                code="SVC",
                name="Service Day",
                condition_type=ScheduleVariant.ConditionType.WEEKLY.value,
                weekdays=[service_date.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code="SVC")
    created: dict[str, ScheduledTrip] = {}
    for public_id, pattern, pattern_stop_ids, start_time, offsets in trips_spec:
        stop_times = [
            StopTimeSpec(
                pattern_stop_id=ps_id,
                arrival_offset_minutes=offset,
                departure_offset_minutes=offset,
            )
            for ps_id, offset in zip(pattern_stop_ids, offsets, strict=True)
        ]
        created[public_id] = create_scheduled_trip(
            schedule,
            variant,
            pattern=pattern,
            public_identifier=public_id,
            start_time=start_time,
            stop_times=stop_times,
        )
    if publish:
        publish_schedule(schedule)
    return created


@pytest.mark.django_db
@pytest.mark.req("FR-005")
def test_departure_board_orders_trips_by_expected_time_including_delayed_and_cancelled() -> None:
    service_date = date(2026, 12, 9)
    stop_a = Stop.objects.create(code="S05-A", name="Alpha")
    stop_hub = Stop.objects.create(code="S05-HUB", name="Central Hub")
    stop_b = Stop.objects.create(code="S05-B", name="Beta")

    line_a, pattern_a, ps_a = _create_line_with_pattern(line_code="L05-A", stops=[stop_a, stop_hub, stop_b])
    line_b, pattern_b, ps_b = _create_line_with_pattern(line_code="L05-B", stops=[stop_hub, stop_b])

    trips_a = _publish_single_day_trips(
        line=line_a,
        service_date=service_date,
        trips_spec=[
            # Scheduled at hub: 08:10 (08:00 + 10m); +20m delay -> expected 08:30.
            ("TA-0800", pattern_a, ps_a, time(8, 0), [0, 10, 20]),
            # Scheduled at hub: 08:18; DIVERTED -> expected 08:18.
            ("TA-0808", pattern_a, ps_a, time(8, 8), [0, 10, 20]),
            # Scheduled at hub: 08:20; DELAY without delayMinutes -> expected 08:20 fallback.
            ("TA-0810", pattern_a, ps_a, time(8, 10), [0, 10, 20]),
        ],
    )
    trips_b = _publish_single_day_trips(
        line=line_b,
        service_date=service_date,
        trips_spec=[
            # Scheduled at hub: 08:10; +2m delay -> expected 08:12 (ties TB-0812, sorts ahead as active).
            ("TB-0810", pattern_b, ps_b, time(8, 10), [0, 15]),
            # Scheduled at hub: 08:12; CANCELLED -> expected* None, stays in 08:12 chronological slot.
            ("TB-0812", pattern_b, ps_b, time(8, 12), [0, 15]),
            # Scheduled at hub: 08:15; ON_TIME -> expected 08:15.
            ("TB-0815", pattern_b, ps_b, time(8, 15), [0, 15]),
        ],
    )

    window_start = datetime(2026, 12, 9, 7, 30, tzinfo=UTC)
    window_end = datetime(2026, 12, 9, 9, 30, tzinfo=UTC)
    author_id = uuid.uuid4()

    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Line A morning delay",
        effective_from=window_start,
        effective_to=window_end,
        delay_minutes=20,
        trip_ids=[trips_a["TA-0800"].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Detour on TA-0808",
        effective_from=window_start,
        effective_to=window_end,
        trip_ids=[trips_a["TA-0808"].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Unspecified delay on TA-0810",
        effective_from=window_start,
        effective_to=window_end,
        trip_ids=[trips_a["TA-0810"].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Minor delay on TB-0810",
        effective_from=window_start,
        effective_to=window_end,
        delay_minutes=2,
        trip_ids=[trips_b["TB-0810"].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.CANCELLATION,
        title="Cancelled TB-0812",
        effective_from=window_start,
        effective_to=window_end,
        trip_ids=[trips_b["TB-0812"].id],
    )

    response = APIClient().get(f"{_stop_departures_url(stop_hub.id)}?serviceDate={service_date.isoformat()}")
    assert response.status_code == 200
    body = response.json()
    assert body["stopCode"] == "S05-HUB"
    assert body["serviceDate"] == "2026-12-09"

    departures = body["departures"]
    assert [item["publicIdentifier"] for item in departures] == [
        "TB-0810",
        "TB-0812",
        "TB-0815",
        "TA-0808",
        "TA-0810",
        "TA-0800",
    ]

    by_trip = {item["publicIdentifier"]: item for item in departures}

    # Delayed earlier trip retains planned times and advances expected times by 20m.
    assert by_trip["TA-0800"]["operationalStatus"] == "DELAYED"
    assert by_trip["TA-0800"]["delayMinutes"] == 20
    assert by_trip["TA-0800"]["departureTime"] == "08:10:00"
    assert by_trip["TA-0800"]["expectedDepartureTime"] == "08:30:00"
    assert by_trip["TA-0800"]["expectedDepartureDayOffset"] == 0

    # Cancelled trip exposes null expected timestamps while keeping planned times and CANCELLED status.
    assert by_trip["TB-0812"]["operationalStatus"] == "CANCELLED"
    assert by_trip["TB-0812"]["delayMinutes"] is None
    assert by_trip["TB-0812"]["departureTime"] == "08:12:00"
    assert by_trip["TB-0812"]["expectedArrivalAt"] is None
    assert by_trip["TB-0812"]["expectedDepartureAt"] is None
    assert by_trip["TB-0812"]["expectedArrivalTime"] is None
    assert by_trip["TB-0812"]["expectedDepartureTime"] is None

    # Active minor-delayed trip at 08:12 expected sorts ahead of cancelled 08:12 trip.
    assert by_trip["TB-0810"]["operationalStatus"] == "DELAYED"
    assert by_trip["TB-0810"]["expectedDepartureTime"] == "08:12:00"

    # Normal and diverted trips retain planned == expected times.
    assert by_trip["TB-0815"]["operationalStatus"] == "ON_TIME"
    assert by_trip["TB-0815"]["expectedDepartureTime"] == "08:15:00"
    assert by_trip["TA-0808"]["operationalStatus"] == "DIVERTED"
    assert by_trip["TA-0808"]["expectedDepartureTime"] == "08:18:00"

    # Delayed trip without explicit delayMinutes keeps operationalStatus=DELAYED and falls back to planned time.
    assert by_trip["TA-0810"]["operationalStatus"] == "DELAYED"
    assert by_trip["TA-0810"]["delayMinutes"] is None
    assert by_trip["TA-0810"]["expectedDepartureTime"] == "08:20:00"


@pytest.mark.django_db
@pytest.mark.req("FR-005")
def test_departure_board_shifts_expected_day_offset_across_midnight() -> None:
    service_date = date(2026, 12, 9)
    stop_origin = Stop.objects.create(code="S05-N1", name="Night Start")
    stop_end = Stop.objects.create(code="S05-N2", name="Night End")

    line, pattern, ps_ids = _create_line_with_pattern(line_code="L05-N", stops=[stop_origin, stop_end])
    trips = _publish_single_day_trips(
        line=line,
        service_date=service_date,
        trips_spec=[("TN-2350", pattern, ps_ids, time(23, 50), [0, 20])],
    )
    planned_dep_utc, _, _ = materialize_service_instant(service_date, time(23, 50), 0)
    register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Late-night delay",
        effective_from=planned_dep_utc - timedelta(minutes=10),
        effective_to=planned_dep_utc + timedelta(minutes=45),
        delay_minutes=15,
        trip_ids=[trips["TN-2350"].id],
    )

    response = APIClient().get(f"{_stop_departures_url(stop_origin.id)}?serviceDate={service_date.isoformat()}")
    assert response.status_code == 200
    dep = response.json()["departures"][0]
    assert dep["departureTime"] == "23:50:00"
    assert dep["departureDayOffset"] == 0
    assert dep["expectedDepartureTime"] == "00:05:00"
    assert dep["expectedDepartureDayOffset"] == 1
    assert dep["scheduledDepartureAt"] == "2026-12-09T23:50:00Z"
    assert dep["expectedDepartureAt"] == "2026-12-10T00:05:00Z"


@pytest.mark.django_db
@pytest.mark.req("FR-005")
def test_departure_board_excludes_other_stops_and_handles_empty_results() -> None:
    service_date = date(2026, 12, 9)
    stop_1 = Stop.objects.create(code="S05-1", name="Stop One")
    stop_2 = Stop.objects.create(code="S05-2", name="Stop Two")
    stop_3 = Stop.objects.create(code="S05-3", name="Stop Three")
    stop_unused = Stop.objects.create(code="S05-EMPTY", name="Unused Stop")
    stop_inactive = Stop.objects.create(code="S05-OFF", name="Closed Stop", status=Stop.Status.INACTIVE)

    # Line 1 has an All-Stops pattern (S1 -> S2 -> S3) and an Express pattern skipping S2 (S1 -> S3).
    line_1, pattern_all, ps_all = _create_line_with_pattern(
        line_code="L05-1",
        stops=[stop_1, stop_2, stop_3],
        direction_label="All Stops",
    )
    pattern_express = set_line_pattern_stops(
        line_1,
        direction_label="Express",
        stop_ids=[stop_1.id, stop_3.id],
    )
    ps_express = list(pattern_express.pattern_stops.order_by("position").values_list("id", flat=True))
    _publish_single_day_trips(
        line=line_1,
        service_date=service_date,
        trips_spec=[
            ("T1-ALL", pattern_all, ps_all, time(9, 0), [0, 8, 16]),
            ("T1-EXP", pattern_express, ps_express, time(9, 5), [0, 12]),
        ],
    )

    # Line 2 only serves S1 -> S3 (never S2).
    line_2, pattern_2, ps_2 = _create_line_with_pattern(line_code="L05-2", stops=[stop_1, stop_3])
    _publish_single_day_trips(
        line=line_2,
        service_date=service_date,
        trips_spec=[("T2-OTHER", pattern_2, ps_2, time(9, 2), [0, 10])],
    )

    # Draft schedule serving S2 must not leak onto the public board.
    line_draft, pattern_draft, ps_draft = _create_line_with_pattern(line_code="L05-DRAFT", stops=[stop_2, stop_3])
    _publish_single_day_trips(
        line=line_draft,
        service_date=service_date,
        trips_spec=[("TD-UNPUB", pattern_draft, ps_draft, time(9, 3), [0, 10])],
        publish=False,
    )

    visitor = APIClient()

    # Stop 2 only lists T1-ALL; Express (same line skipping S2), Line 2, and draft trip are excluded.
    resp_s2 = visitor.get(f"{_stop_departures_url(stop_2.id)}?serviceDate={service_date.isoformat()}")
    assert resp_s2.status_code == 200
    assert [item["publicIdentifier"] for item in resp_s2.json()["departures"]] == ["T1-ALL"]

    # Unmatched serviceDate returns an empty board.
    resp_other_date = visitor.get(f"{_stop_departures_url(stop_2.id)}?serviceDate=2026-12-13")
    assert resp_other_date.status_code == 200
    assert resp_other_date.json()["departures"] == []

    # Active stop with no serving routes handles an empty board cleanly.
    resp_unused = visitor.get(f"{_stop_departures_url(stop_unused.id)}?serviceDate={service_date.isoformat()}")
    assert resp_unused.status_code == 200
    assert resp_unused.json()["stopCode"] == "S05-EMPTY"
    assert resp_unused.json()["departures"] == []

    # Inactive and unknown stops return 404.
    assert (
        visitor.get(f"{_stop_departures_url(stop_inactive.id)}?serviceDate={service_date.isoformat()}").status_code
        == 404
    )
    assert (
        visitor.get(f"{_stop_departures_url(uuid.uuid4())}?serviceDate={service_date.isoformat()}").status_code == 404
    )
