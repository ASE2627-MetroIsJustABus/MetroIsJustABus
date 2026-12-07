"""Tests for filtering schedules and departures by date and time window (FR-007)."""

import uuid
from datetime import UTC, date, datetime, time

import pytest
from rest_framework.test import APIClient

from disruptions.services import register_disruption
from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import ScheduledTrip
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule


def _create_line_and_stops(
    *,
    line_code: str,
    stop_codes: list[str],
    service_date: date,
    trips_spec: list[tuple[str, time, list[int]]],
    variant_code: str = "TARGET",
) -> tuple[Line, list[Stop], dict[str, ScheduledTrip]]:
    """Create and publish a line with trips matching service_date's weekday."""
    line = Line.objects.create(code=line_code, name=f"Line {line_code}")
    stops = [Stop.objects.create(code=code, name=f"Stop {code}") for code in stop_codes]
    pattern: RoutePattern = set_line_pattern_stops(
        line,
        direction_label="Corridor",
        stop_ids=[stop.id for stop in stops],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    schedule = create_schedule(
        line=line,
        name=f"{line_code} Schedule",
        valid_from=service_date,
        valid_to=service_date,
        variants=[
            VariantSpec(
                code=variant_code,
                name=f"Variant {variant_code}",
                condition_type="WEEKLY",
                weekdays=[service_date.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code=variant_code)
    trips: dict[str, ScheduledTrip] = {}
    for public_id, start_time, offsets in trips_spec:
        stop_times = [
            StopTimeSpec(
                pattern_stop_id=ps_id,
                arrival_offset_minutes=offset,
                departure_offset_minutes=offset,
            )
            for ps_id, offset in zip(pattern_stop_ids, offsets, strict=True)
        ]
        trips[public_id] = create_scheduled_trip(
            schedule,
            variant,
            pattern=pattern,
            public_identifier=public_id,
            start_time=start_time,
            stop_times=stop_times,
        )
    publish_schedule(schedule)
    return line, stops, trips


def _trip_ids(resp_json: dict[str, object]) -> list[str]:
    """Return ordered trip publicIdentifiers from a LineSchedule response payload."""
    trips = resp_json["trips"]
    assert isinstance(trips, list)
    return [str(t["publicIdentifier"]) for t in trips]


def _departure_ids(resp_json: dict[str, object]) -> list[str]:
    """Return ordered trip publicIdentifiers from a StopDepartures response payload."""
    departures = resp_json["departures"]
    assert isinstance(departures, list)
    return [str(d["publicIdentifier"]) for d in departures]


@pytest.mark.django_db
@pytest.mark.req("FR-007")
@pytest.mark.req("FR-024")
def test_line_schedule_filters_by_date_and_time_window_with_inclusive_bounds() -> None:
    """Line schedule filtering respects inclusive [fromTime, toTime], one-sided bounds, and empty windows."""
    service_date = date(2026, 12, 7)  # Monday
    other_date = date(2026, 12, 8)  # Tuesday (outside schedule validity)
    line, _stops, _trips = _create_line_and_stops(
        line_code="L-FR7-SCH",
        stop_codes=["W7-A", "W7-B"],
        service_date=service_date,
        trips_spec=[
            ("T-0759", time(7, 59), [0, 15]),
            ("T-0800", time(8, 0), [0, 15]),
            ("T-0830", time(8, 30), [0, 15]),
            ("T-0900", time(9, 0), [0, 15]),
            ("T-0901", time(9, 1), [0, 15]),
        ],
    )
    anonymous = APIClient()
    base_url = f"/api/core/v1/lines/{line.id}/schedule"

    # Both bounds inclusive; trip starting at 09:00 keeps full stopTimes even past 09:00.
    full = anonymous.get(f"{base_url}?serviceDate={service_date.isoformat()}&fromTime=08:00&toTime=09:00")
    assert full.status_code == 200
    assert _trip_ids(full.json()) == ["T-0800", "T-0830", "T-0900"]
    assert len(full.json()["trips"][-1]["stopTimes"]) == 2

    # Second-precision exclusion right at boundary edges.
    tight = anonymous.get(f"{base_url}?serviceDate={service_date.isoformat()}&fromTime=08:00:01&toTime=08:59:59")
    assert tight.status_code == 200
    assert _trip_ids(tight.json()) == ["T-0830"]

    # Equal bounds match exact timestamp.
    exact = anonymous.get(f"{base_url}?serviceDate={service_date.isoformat()}&fromTime=08:30:00&toTime=08:30:00")
    assert exact.status_code == 200
    assert _trip_ids(exact.json()) == ["T-0830"]

    # One-sided lower and upper bounds.
    from_only = anonymous.get(f"{base_url}?serviceDate={service_date.isoformat()}&fromTime=09:00")
    assert from_only.status_code == 200
    assert _trip_ids(from_only.json()) == ["T-0900", "T-0901"]

    to_only = anonymous.get(f"{base_url}?serviceDate={service_date.isoformat()}&toTime=08:00")
    assert to_only.status_code == 200
    assert _trip_ids(to_only.json()) == ["T-0759", "T-0800"]

    # Empty result inside a valid schedule and date without service.
    empty = anonymous.get(f"{base_url}?serviceDate={service_date.isoformat()}&fromTime=12:00&toTime=13:00")
    assert empty.status_code == 200
    assert empty.json()["schedule"] is not None
    assert empty.json()["variant"] is not None
    assert _trip_ids(empty.json()) == []

    no_service = anonymous.get(f"{base_url}?serviceDate={other_date.isoformat()}&fromTime=08:00&toTime=09:00")
    assert no_service.status_code == 200
    assert no_service.json()["schedule"] is None
    assert _trip_ids(no_service.json()) == []


@pytest.mark.django_db
@pytest.mark.req("FR-007")
def test_stop_departures_filters_by_stop_departure_time_and_inclusive_bounds() -> None:
    """Stop departure filtering evaluates scheduledDepartureAt at the queried stop."""
    service_date = date(2026, 12, 7)
    _line, stops, _trips = _create_line_and_stops(
        line_code="L-FR7-DEP",
        stop_codes=["D7-1", "D7-2"],
        service_date=service_date,
        trips_spec=[
            ("T-0744", time(7, 44), [0, 15]),  # Stop 2 at 07:59
            ("T-0745", time(7, 45), [0, 15]),  # Stop 2 at 08:00 (exact start)
            ("T-0815", time(8, 15), [0, 15]),  # Stop 2 at 08:30
            ("T-0845", time(8, 45), [0, 15]),  # Stop 2 at 09:00 (exact end)
            ("T-0846", time(8, 46), [0, 15]),  # Stop 2 at 09:01
        ],
    )
    anonymous = APIClient()
    stop_url = f"/api/core/v1/stops/{stops[1].id}/departures"

    windowed = anonymous.get(f"{stop_url}?serviceDate={service_date.isoformat()}&fromTime=08:00&toTime=09:00")
    assert windowed.status_code == 200
    assert _departure_ids(windowed.json()) == ["T-0745", "T-0815", "T-0845"]

    exact = anonymous.get(f"{stop_url}?serviceDate={service_date.isoformat()}&fromTime=08:30&toTime=08:30")
    assert exact.status_code == 200
    assert _departure_ids(exact.json()) == ["T-0815"]

    from_only = anonymous.get(f"{stop_url}?serviceDate={service_date.isoformat()}&fromTime=09:00")
    assert from_only.status_code == 200
    assert _departure_ids(from_only.json()) == ["T-0845", "T-0846"]

    empty = anonymous.get(f"{stop_url}?serviceDate={service_date.isoformat()}&fromTime=10:00&toTime=11:00")
    assert empty.status_code == 200
    assert _departure_ids(empty.json()) == []


@pytest.mark.django_db
@pytest.mark.req("FR-007")
def test_time_window_retains_delayed_and_cancelled_trips_and_excludes_next_day_rollover() -> None:
    """Filtering uses planned scheduled times on serviceDate, keeping delayed/cancelled slots and ignoring rollover."""
    service_date = date(2026, 12, 10)
    line, stops, trips = _create_line_and_stops(
        line_code="L-FR7-DIS",
        stop_codes=["X7-1", "X7-2"],
        service_date=service_date,
        trips_spec=[
            ("T-EARLY", time(0, 15), [0, 10]),  # Stop 2 at 00:25 same service_date
            ("T-CANCELLED", time(8, 30), [0, 0]),
            ("T-DELAYED", time(8, 45), [0, 0]),  # Expected shifts to 09:10; planned stays in 08:00..09:00
            ("T-OVERNIGHT", time(23, 50), [0, 25]),  # Stop 2 at 00:15 next calendar day (dayOffset=1)
        ],
    )
    author_id = uuid.uuid4()
    eff_from = datetime(2026, 12, 10, 7, 0, tzinfo=UTC)
    eff_to = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
    register_disruption(
        author_id=author_id,
        disruption_type="DELAY",
        title="Minor delay",
        delay_minutes=25,
        effective_from=eff_from,
        effective_to=eff_to,
        trip_ids=[trips["T-DELAYED"].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type="CANCELLATION",
        title="Trip cancelled",
        effective_from=eff_from,
        effective_to=eff_to,
        trip_ids=[trips["T-CANCELLED"].id],
    )

    anonymous = APIClient()
    sch = anonymous.get(
        f"/api/core/v1/lines/{line.id}/schedule?serviceDate={service_date.isoformat()}&fromTime=08:00&toTime=09:00"
    )
    assert sch.status_code == 200
    assert _trip_ids(sch.json()) == ["T-CANCELLED", "T-DELAYED"]

    dep = anonymous.get(
        f"/api/core/v1/stops/{stops[1].id}/departures?serviceDate={service_date.isoformat()}&fromTime=08:00&toTime=09:00"
    )
    assert dep.status_code == 200
    assert _departure_ids(dep.json()) == ["T-CANCELLED", "T-DELAYED"]

    # Post-midnight rollover stop from T-OVERNIGHT (00:15 dayOffset=1) must not appear in 00:00..01:00 of service_date.
    early_dep = anonymous.get(
        f"/api/core/v1/stops/{stops[1].id}/departures?serviceDate={service_date.isoformat()}&fromTime=00:00&toTime=01:00"
    )
    assert early_dep.status_code == 200
    assert _departure_ids(early_dep.json()) == ["T-EARLY"]


@pytest.mark.django_db
@pytest.mark.req("FR-007")
@pytest.mark.req("NFR-033")
def test_time_window_respects_europe_lisbon_dst_transition() -> None:
    """Local time-window bounds match Europe/Lisbon local times cleanly across DST spring-forward."""
    dst_date = date(2026, 3, 29)  # Europe/Lisbon jumps 01:00 -> 02:00
    line, stops, _trips = _create_line_and_stops(
        line_code="L-FR7-DST",
        stop_codes=["DST-1", "DST-2"],
        service_date=dst_date,
        trips_spec=[
            ("T-PRE-DST", time(0, 30), [0, 15]),
            ("T-POST-DST", time(2, 30), [0, 15]),
        ],
    )
    anonymous = APIClient()

    dep = anonymous.get(
        f"/api/core/v1/stops/{stops[1].id}/departures?serviceDate={dst_date.isoformat()}&fromTime=02:00&toTime=03:00"
    )
    assert dep.status_code == 200
    assert _departure_ids(dep.json()) == ["T-POST-DST"]

    sch = anonymous.get(
        f"/api/core/v1/lines/{line.id}/schedule?serviceDate={dst_date.isoformat()}&fromTime=00:30&toTime=02:30"
    )
    assert sch.status_code == 200
    assert _trip_ids(sch.json()) == ["T-PRE-DST", "T-POST-DST"]


@pytest.mark.django_db
@pytest.mark.req("FR-007")
@pytest.mark.parametrize(
    "query_string",
    [
        "fromTime=09:00&toTime=08:00",
        "fromTime=09:00:01&toTime=09:00:00",
        "fromTime=25:00",
        "toTime=not-a-time",
    ],
)
def test_invalid_time_window_queries_return_400(query_string: str) -> None:
    """Reversed or malformed time-window bounds return 400 Bad Request on both endpoints."""
    service_date = date(2026, 12, 7)
    line, stops, _trips = _create_line_and_stops(
        line_code="L-FR7-ERR",
        stop_codes=["E7-1"],
        service_date=service_date,
        trips_spec=[("T-0800", time(8, 0), [0])],
    )
    anonymous = APIClient()

    sch_resp = anonymous.get(f"/api/core/v1/lines/{line.id}/schedule?{query_string}")
    assert sch_resp.status_code == 400
    assert "error" in sch_resp.json()

    dep_resp = anonymous.get(f"/api/core/v1/stops/{stops[0].id}/departures?{query_string}")
    assert dep_resp.status_code == 400
    assert "error" in dep_resp.json()
