"""Tests for showing trip operational status and delay duration (FR-011)."""

import uuid
from datetime import UTC, date, datetime, time

import pytest
from rest_framework.test import APIClient

from disruptions.models import Disruption
from disruptions.services import close_disruption, register_disruption
from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import ScheduledTrip, ScheduleVariant
from schedules.selectors import materialize_service_instant
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule


def _line_schedule_url(line_id: uuid.UUID) -> str:
    """Build the public line schedule endpoint URL."""
    return f"/api/core/v1/lines/{line_id}/schedule"


def _stop_departures_url(stop_id: uuid.UUID) -> str:
    """Build the public stop departures endpoint URL."""
    return f"/api/core/v1/stops/{stop_id}/departures"


def _setup_published_line(
    *,
    line_code: str,
    stop_codes: list[str],
    trip_specs: list[tuple[str, time, list[int]]],
    service_date: date,
) -> tuple[Line, list[Stop], list[ScheduledTrip]]:
    """Create and publish a line with stops and dated trips for a service_date."""
    line = Line.objects.create(code=line_code, name=f"Line {line_code}")
    stops = [Stop.objects.create(code=code, name=f"Stop {code}") for code in stop_codes]
    pattern: RoutePattern = set_line_pattern_stops(
        line,
        direction_label="Outbound",
        stop_ids=[stop.id for stop in stops],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))

    schedule = create_schedule(
        line=line,
        name=f"{line_code} Timetable",
        valid_from=service_date,
        valid_to=service_date,
        variants=[
            VariantSpec(
                code="WKDAY",
                name="Service Day",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[service_date.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code="WKDAY")
    trips: list[ScheduledTrip] = []
    for public_id, start_time, offsets in trip_specs:
        stop_times = [
            StopTimeSpec(
                pattern_stop_id=ps_id,
                arrival_offset_minutes=offset,
                departure_offset_minutes=offset,
            )
            for ps_id, offset in zip(pattern_stop_ids, offsets, strict=True)
        ]
        trips.append(
            create_scheduled_trip(
                schedule,
                variant,
                pattern=pattern,
                public_identifier=public_id,
                start_time=start_time,
                stop_times=stop_times,
            )
        )
    publish_schedule(schedule)
    return line, stops, trips


def _index_by_id(items: list[dict[str, object]], key: str) -> dict[str, dict[str, object]]:
    return {str(item[key]): item for item in items}


@pytest.mark.django_db
@pytest.mark.req("FR-011")
def test_schedule_and_departures_show_all_four_trip_operational_states() -> None:
    service_date = date(2026, 12, 7)
    line, stops, trips = _setup_published_line(
        line_code="L-FR11",
        stop_codes=["S11-A", "S11-B"],
        trip_specs=[
            ("T-ONTIME", time(8, 0), [0, 20]),
            ("T-DELAYED", time(9, 0), [0, 20]),
            ("T-CANCELLED", time(10, 0), [0, 20]),
            ("T-DIVERTED", time(11, 0), [0, 20]),
        ],
        service_date=service_date,
    )
    trip_on_time, trip_delayed, trip_cancelled, trip_diverted = trips
    author_id = uuid.uuid4()

    delay_start, _, _ = materialize_service_instant(service_date, time(9, 0), 0)
    delay_end, _, _ = materialize_service_instant(service_date, time(9, 0), 20)
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Signal delay on 09:00 trip",
        delay_minutes=14,
        effective_from=delay_start,
        effective_to=delay_end,
        trip_ids=[trip_delayed.id],
    )

    cancel_start, _, _ = materialize_service_instant(service_date, time(10, 0), 0)
    cancel_end, _, _ = materialize_service_instant(service_date, time(10, 0), 20)
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.CANCELLATION,
        title="Trip cancelled due to crew shortage",
        effective_from=cancel_start,
        effective_to=cancel_end,
        trip_ids=[trip_cancelled.id],
    )

    divert_start, _, _ = materialize_service_instant(service_date, time(11, 0), 0)
    divert_end, _, _ = materialize_service_instant(service_date, time(11, 0), 20)
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Roadworks diversion",
        effective_from=divert_start,
        effective_to=divert_end,
        trip_ids=[trip_diverted.id],
    )

    visitor = APIClient()
    schedule_resp = visitor.get(f"{_line_schedule_url(line.id)}?serviceDate={service_date.isoformat()}")
    assert schedule_resp.status_code == 200
    trips_by_id = _index_by_id(schedule_resp.json()["trips"], "id")

    assert trips_by_id[str(trip_on_time.id)]["operationalStatus"] == "ON_TIME"
    assert trips_by_id[str(trip_on_time.id)]["delayMinutes"] is None
    assert trips_by_id[str(trip_delayed.id)]["operationalStatus"] == "DELAYED"
    assert trips_by_id[str(trip_delayed.id)]["delayMinutes"] == 14
    assert trips_by_id[str(trip_cancelled.id)]["operationalStatus"] == "CANCELLED"
    assert trips_by_id[str(trip_cancelled.id)]["delayMinutes"] is None
    assert trips_by_id[str(trip_diverted.id)]["operationalStatus"] == "DIVERTED"
    assert trips_by_id[str(trip_diverted.id)]["delayMinutes"] is None

    departures_resp = visitor.get(f"{_stop_departures_url(stops[0].id)}?serviceDate={service_date.isoformat()}")
    assert departures_resp.status_code == 200
    deps_by_trip = _index_by_id(departures_resp.json()["departures"], "tripId")

    assert deps_by_trip[str(trip_on_time.id)]["operationalStatus"] == "ON_TIME"
    assert deps_by_trip[str(trip_on_time.id)]["delayMinutes"] is None
    assert deps_by_trip[str(trip_delayed.id)]["operationalStatus"] == "DELAYED"
    assert deps_by_trip[str(trip_delayed.id)]["delayMinutes"] == 14
    assert deps_by_trip[str(trip_cancelled.id)]["operationalStatus"] == "CANCELLED"
    assert deps_by_trip[str(trip_cancelled.id)]["delayMinutes"] is None
    assert deps_by_trip[str(trip_diverted.id)]["operationalStatus"] == "DIVERTED"
    assert deps_by_trip[str(trip_diverted.id)]["delayMinutes"] is None


@pytest.mark.django_db
@pytest.mark.req("FR-011")
def test_scope_matching_excludes_unrelated_periods_closed_and_other_disruptions() -> None:
    service_date = date(2026, 12, 8)
    line_a, stops_a, trips_a = _setup_published_line(
        line_code="L-FR11A",
        stop_codes=["S11A-1", "S11A-2"],
        trip_specs=[
            ("TA-0800", time(8, 0), [0, 30]),
            ("TA-1200", time(12, 0), [0, 30]),
        ],
        service_date=service_date,
    )
    line_b, _, trips_b = _setup_published_line(
        line_code="L-FR11B",
        stop_codes=["S11B-1", "S11B-2"],
        trip_specs=[("TB-0800", time(8, 0), [0, 30])],
        service_date=service_date,
    )
    author_id = uuid.uuid4()
    t08_start, _, _ = materialize_service_instant(service_date, time(8, 0), 0)
    t08_end, _, _ = materialize_service_instant(service_date, time(8, 0), 30)

    # Line-scoped delay covering only 08:00..08:30 (TA-1200 and line_b remain ON_TIME).
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Morning corridor delay",
        delay_minutes=9,
        effective_from=t08_start,
        effective_to=t08_end,
        line_ids=[line_a.id],
    )
    # Stop-scoped OTHER disruption on line_b's stop must not alter operationalStatus.
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Platform maintenance notice",
        effective_from=datetime(2026, 12, 8, 0, 0, tzinfo=UTC),
        effective_to=datetime(2026, 12, 9, 0, 0, tzinfo=UTC),
        line_ids=[line_b.id],
    )
    # Closed cancellation on TA-1200 must not apply.
    t12_start, _, _ = materialize_service_instant(service_date, time(12, 0), 0)
    t12_end, _, _ = materialize_service_instant(service_date, time(12, 0), 30)
    closed = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.CANCELLATION,
        title="Cleared incident",
        effective_from=t12_start,
        effective_to=t12_end,
        trip_ids=[trips_a[1].id],
    )
    close_disruption(disruption_id=closed.id, actor_id=author_id)

    # Stop-scoped diversion on stops_a[1] affecting TA-1200 during 12:00..12:30.
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Stop detour",
        effective_from=t12_start,
        effective_to=t12_end,
        stop_ids=[stops_a[1].id],
    )

    visitor = APIClient()
    a_trips = _index_by_id(
        visitor.get(f"{_line_schedule_url(line_a.id)}?serviceDate={service_date.isoformat()}").json()["trips"],
        "id",
    )
    b_trips = _index_by_id(
        visitor.get(f"{_line_schedule_url(line_b.id)}?serviceDate={service_date.isoformat()}").json()["trips"],
        "id",
    )

    assert a_trips[str(trips_a[0].id)]["operationalStatus"] == "DELAYED"
    assert a_trips[str(trips_a[0].id)]["delayMinutes"] == 9
    assert a_trips[str(trips_a[1].id)]["operationalStatus"] == "DIVERTED"
    assert a_trips[str(trips_a[1].id)]["delayMinutes"] is None
    assert b_trips[str(trips_b[0].id)]["operationalStatus"] == "ON_TIME"
    assert b_trips[str(trips_b[0].id)]["delayMinutes"] is None


@pytest.mark.django_db
@pytest.mark.req("FR-011")
def test_multiple_disruptions_follow_severity_precedence_and_max_delay() -> None:
    service_date = date(2026, 12, 9)
    line, _, trips = _setup_published_line(
        line_code="L-FR11P",
        stop_codes=["S11P-1", "S11P-2"],
        trip_specs=[
            ("TP-MULTI-DELAY", time(8, 0), [0, 20]),
            ("TP-DIV-DELAY", time(9, 0), [0, 20]),
            ("TP-CANCEL-ALL", time(10, 0), [0, 20]),
            ("TP-DELAY-NO-MIN", time(11, 0), [0, 20]),
        ],
        service_date=service_date,
    )
    author_id = uuid.uuid4()
    day_start = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    day_end = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)

    # Two delays on TP-MULTI-DELAY -> max delay wins.
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Minor delay",
        delay_minutes=5,
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[0].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Major delay",
        delay_minutes=22,
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[0].id],
    )

    # Diversion + Delay on TP-DIV-DELAY -> DIVERTED with delayMinutes=None.
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Delay component",
        delay_minutes=10,
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[1].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Diversion overrides delay",
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[1].id],
    )

    # Cancellation + Diversion + Delay on TP-CANCEL-ALL -> CANCELLED with delayMinutes=None.
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Initial delay",
        delay_minutes=15,
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[2].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Temporary diversion",
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[2].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.CANCELLATION,
        title="Final cancellation",
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[2].id],
    )

    # Delay without explicit delayMinutes -> DELAYED with delayMinutes=None.
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Unquantified delay",
        delay_minutes=None,
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips[3].id],
    )

    visitor = APIClient()
    trips_by_id = _index_by_id(
        visitor.get(f"{_line_schedule_url(line.id)}?serviceDate={service_date.isoformat()}").json()["trips"],
        "id",
    )

    assert trips_by_id[str(trips[0].id)]["operationalStatus"] == "DELAYED"
    assert trips_by_id[str(trips[0].id)]["delayMinutes"] == 22
    assert trips_by_id[str(trips[1].id)]["operationalStatus"] == "DIVERTED"
    assert trips_by_id[str(trips[1].id)]["delayMinutes"] is None
    assert trips_by_id[str(trips[2].id)]["operationalStatus"] == "CANCELLED"
    assert trips_by_id[str(trips[2].id)]["delayMinutes"] is None
    assert trips_by_id[str(trips[3].id)]["operationalStatus"] == "DELAYED"
    assert trips_by_id[str(trips[3].id)]["delayMinutes"] is None
