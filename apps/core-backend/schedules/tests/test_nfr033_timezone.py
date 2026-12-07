"""Tests for UTC persistence, local display, and DST transitions (NFR-033)."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from rest_framework.test import APIClient

from common.clock import to_iso
from network.models import Line, Stop
from network.services import set_line_pattern_stops
from schedules.models import ScheduleVariant
from schedules.selectors import (
    _service_day_window,
    materialize_service_instant,
    operating_today,
    resolve_service_date,
    to_service_date,
)
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule

LISBON_TZ = ZoneInfo("Europe/Lisbon")


class _FixedClock:
    """Deterministic clock stub for testing UTC-to-local date resolution."""

    def __init__(self, instant: datetime) -> None:
        self._instant = instant

    def now(self) -> datetime:
        return self._instant


def _publish_dst_trip(
    *,
    line_code: str,
    service_date: date,
    start_time: time,
    offsets: list[int],
) -> tuple[Line, list[Stop]]:
    """Create and publish a single-day schedule with one two-stop trip."""
    line = Line.objects.create(code=line_code, name=f"Line {line_code}")
    stops = [
        Stop.objects.create(code=f"{line_code}-A", name="Origin"),
        Stop.objects.create(code=f"{line_code}-B", name="Terminus"),
    ]
    pattern = set_line_pattern_stops(
        line,
        direction_label="Outbound",
        stop_ids=[s.id for s in stops],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    schedule = create_schedule(
        line=line,
        name=f"{line_code} Schedule",
        valid_from=service_date,
        valid_to=service_date,
        variants=[
            VariantSpec(
                code="DST",
                name="DST Day",
                condition_type=ScheduleVariant.ConditionType.WEEKLY.value,
                weekdays=[service_date.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code="DST")
    stop_times = [
        StopTimeSpec(
            pattern_stop_id=ps_id,
            arrival_offset_minutes=offset,
            departure_offset_minutes=offset,
        )
        for ps_id, offset in zip(pattern_stop_ids, offsets, strict=True)
    ]
    create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier=f"{line_code}-T1",
        start_time=start_time,
        stop_times=stop_times,
    )
    publish_schedule(schedule)
    return line, stops


@pytest.mark.unit
@pytest.mark.req("NFR-033")
def test_spring_forward_dst_preserves_utc_instants_and_local_display() -> None:
    """Europe/Lisbon spring-forward (2026-03-29: 01:00 -> 02:00 WEST) has a 23h day."""
    spring_date = date(2026, 3, 29)

    day_start, day_end = _service_day_window(spring_date)
    assert day_start == datetime(2026, 3, 29, 0, 0, tzinfo=UTC)
    assert day_end == datetime(2026, 3, 29, 23, 0, tzinfo=UTC)
    assert (day_end - day_start) == timedelta(hours=23)

    # 00:30 WET (00:30Z) + 60 elapsed minutes = 01:30Z, displayed as 02:30:00 WEST.
    start_utc, start_local, start_day = materialize_service_instant(spring_date, time(0, 30), 0)
    end_utc, end_local, end_day = materialize_service_instant(spring_date, time(0, 30), 60)

    assert start_utc == datetime(2026, 3, 29, 0, 30, tzinfo=UTC)
    assert start_local == "00:30:00"
    assert start_day == 0

    assert end_utc == datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    assert (end_utc - start_utc) == timedelta(minutes=60)
    assert end_local == "02:30:00"
    assert end_day == 0

    # Round-tripping through Europe/Lisbon never mutates the underlying UTC instant.
    assert end_utc.astimezone(LISBON_TZ).astimezone(UTC) == end_utc
    assert to_iso(end_utc.astimezone(LISBON_TZ)) == "2026-03-29T01:30:00Z"


@pytest.mark.unit
@pytest.mark.req("NFR-033")
def test_fall_back_dst_preserves_utc_instants_and_local_display() -> None:
    """Europe/Lisbon fall-back (2026-10-25: 02:00 -> 01:00 WET) has a 25h day."""
    fall_date = date(2026, 10, 25)

    day_start, day_end = _service_day_window(fall_date)
    assert day_start == datetime(2026, 10, 24, 23, 0, tzinfo=UTC)
    assert day_end == datetime(2026, 10, 26, 0, 0, tzinfo=UTC)
    assert (day_end - day_start) == timedelta(hours=25)

    # 00:30 WEST (2026-10-24T23:30Z) + 90 elapsed minutes = 2026-10-25T01:00Z (second 01:00, WET).
    start_utc, start_local, start_day = materialize_service_instant(fall_date, time(0, 30), 0)
    end_utc, end_local, end_day = materialize_service_instant(fall_date, time(0, 30), 90)

    assert start_utc == datetime(2026, 10, 24, 23, 30, tzinfo=UTC)
    assert start_local == "00:30:00"
    assert start_day == 0

    assert end_utc == datetime(2026, 10, 25, 1, 0, tzinfo=UTC)
    assert (end_utc - start_utc) == timedelta(minutes=90)
    assert end_local == "01:00:00"
    assert end_day == 0

    # Round-tripping through Europe/Lisbon preserves the exact UTC instant.
    assert end_utc.astimezone(LISBON_TZ).astimezone(UTC) == end_utc
    assert to_iso(end_utc.astimezone(LISBON_TZ)) == "2026-10-25T01:00:00Z"


@pytest.mark.unit
@pytest.mark.req("NFR-033")
def test_operating_date_resolution_across_winter_summer_and_dst_boundaries() -> None:
    """UTC instants map to the correct local calendar date in Europe/Lisbon."""
    # Winter (WET, +00:00): 23:30 UTC is still the same local calendar day.
    winter_instant = datetime(2026, 1, 15, 23, 30, tzinfo=UTC)
    assert to_service_date(winter_instant) == date(2026, 1, 15)
    assert operating_today(_FixedClock(winter_instant)) == date(2026, 1, 15)

    # Summer (WEST, +01:00): 23:30 UTC is already the next local calendar day.
    summer_instant = datetime(2026, 7, 15, 23, 30, tzinfo=UTC)
    assert to_service_date(summer_instant) == date(2026, 7, 16)
    assert resolve_service_date(None, clock=_FixedClock(summer_instant)) == date(2026, 7, 16)

    # Fall-back eve (WEST, +01:00) vs fall-back night (WET, +00:00).
    assert to_service_date(datetime(2026, 10, 24, 23, 30, tzinfo=UTC)) == date(2026, 10, 25)
    assert to_service_date(datetime(2026, 10, 25, 23, 30, tzinfo=UTC)) == date(2026, 10, 25)


@pytest.mark.django_db
@pytest.mark.req("NFR-033")
def test_schedule_and_departure_apis_return_utc_z_and_local_dst_times() -> None:
    """API responses persist/serialize UTC Z instants alongside Europe/Lisbon local times."""
    spring_date = date(2026, 3, 29)
    fall_date = date(2026, 10, 25)

    spring_line, spring_stops = _publish_dst_trip(
        line_code="L-SPR",
        service_date=spring_date,
        start_time=time(0, 30),
        offsets=[0, 60],
    )
    fall_line, _ = _publish_dst_trip(
        line_code="L-FAL",
        service_date=fall_date,
        start_time=time(0, 30),
        offsets=[0, 90],
    )

    # Persisted model timestamps are timezone-aware UTC.
    spring_line.refresh_from_db()
    assert spring_line.created_at.tzinfo == UTC
    assert spring_line.updated_at.tzinfo == UTC

    client = APIClient()

    spring_resp = client.get(f"/api/core/v1/lines/{spring_line.id}/schedule?serviceDate=2026-03-29")
    assert spring_resp.status_code == 200
    spring_stops_out = spring_resp.json()["trips"][0]["stopTimes"]
    assert spring_stops_out[0]["departureTime"] == "00:30:00"
    assert spring_stops_out[0]["scheduledDepartureAt"] == "2026-03-29T00:30:00Z"
    assert spring_stops_out[1]["arrivalTime"] == "02:30:00"
    assert spring_stops_out[1]["scheduledArrivalAt"] == "2026-03-29T01:30:00Z"

    fall_resp = client.get(f"/api/core/v1/lines/{fall_line.id}/schedule?serviceDate=2026-10-25")
    assert fall_resp.status_code == 200
    fall_stops_out = fall_resp.json()["trips"][0]["stopTimes"]
    assert fall_stops_out[0]["departureTime"] == "00:30:00"
    assert fall_stops_out[0]["scheduledDepartureAt"] == "2026-10-24T23:30:00Z"
    assert fall_stops_out[1]["arrivalTime"] == "01:00:00"
    assert fall_stops_out[1]["scheduledArrivalAt"] == "2026-10-25T01:00:00Z"

    # Stop departure board also formats UTC Z timestamps and local HH:MM:SS times.
    dep_resp = client.get(f"/api/core/v1/stops/{spring_stops[1].id}/departures?serviceDate=2026-03-29")
    assert dep_resp.status_code == 200
    departure = dep_resp.json()["departures"][0]
    assert departure["departureTime"] == "02:30:00"
    assert departure["expectedDepartureTime"] == "02:30:00"
    assert departure["scheduledDepartureAt"] == "2026-03-29T01:30:00Z"
    assert departure["expectedDepartureAt"] == "2026-03-29T01:30:00Z"
