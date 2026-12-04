"""Tests verifying schedule and departure views adjust identically for disruptions (FR-013)."""

import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from disruptions.models import Disruption
from disruptions.services import register_disruption
from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import ScheduledTrip, ScheduleVariant
from schedules.selectors import materialize_service_instant
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule

_TIMING_FIELDS = (
    "arrivalTime",
    "arrivalDayOffset",
    "departureTime",
    "departureDayOffset",
    "scheduledArrivalAt",
    "scheduledDepartureAt",
    "expectedArrivalTime",
    "expectedArrivalDayOffset",
    "expectedDepartureTime",
    "expectedDepartureDayOffset",
    "expectedArrivalAt",
    "expectedDepartureAt",
)


def _setup_published_corridor(
    *,
    line_code: str,
    stop_codes: list[str],
    service_date: date,
    trips_spec: list[tuple[str, time, list[int]]],
) -> tuple[Line, list[Stop], dict[str, ScheduledTrip]]:
    """Create and publish a dated corridor line with the requested stops and trips."""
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
        name=f"{line_code} Timetable",
        valid_from=service_date,
        valid_to=service_date,
        variants=[
            VariantSpec(
                code="DAY",
                name="Service Day",
                condition_type=ScheduleVariant.ConditionType.WEEKLY.value,
                weekdays=[service_date.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code="DAY")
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


def _timing_snapshot(item: dict[str, object]) -> dict[str, object]:
    """Extract the 12 planned and expected timing fields from a schedule stop time or departure item."""
    return {field: item[field] for field in _TIMING_FIELDS}


@pytest.mark.django_db
@pytest.mark.req("FR-013")
def test_schedule_and_departure_views_reflect_same_cancellation_delay_and_normal_trips() -> None:
    """Both schedule and departure views mark cancelled trips, adjust delayed times, and keep normal trips intact."""
    service_date = date(2026, 12, 10)
    line, stops, trips = _setup_published_corridor(
        line_code="L-FR13",
        stop_codes=["S13-1", "S13-2", "S13-3"],
        service_date=service_date,
        trips_spec=[
            ("T-EARLY-NORMAL", time(8, 0), [0, 10, 20]),
            ("T-DELAYED", time(8, 15), [0, 10, 20]),
            ("T-CANCELLED", time(8, 20), [0, 10, 20]),
            ("T-LATE-NORMAL", time(8, 25), [0, 10, 20]),
        ],
    )
    author_id = uuid.uuid4()
    window_start = datetime(2026, 12, 10, 7, 30, tzinfo=UTC)
    window_end = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)

    delay_disruption = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Signal fault delay",
        delay_minutes=12,
        effective_from=window_start,
        effective_to=window_end,
        trip_ids=[trips["T-DELAYED"].id],
    )
    cancel_disruption = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.CANCELLATION.value,
        title="Driver unavailable",
        effective_from=window_start,
        effective_to=window_end,
        trip_ids=[trips["T-CANCELLED"].id],
    )

    visitor = APIClient()
    schedule_resp = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={service_date.isoformat()}")
    assert schedule_resp.status_code == 200
    schedule_trips = schedule_resp.json()["trips"]
    # Line schedule preserves planned timetable order.
    assert [t["publicIdentifier"] for t in schedule_trips] == [
        "T-EARLY-NORMAL",
        "T-DELAYED",
        "T-CANCELLED",
        "T-LATE-NORMAL",
    ]
    sched_by_id = {t["publicIdentifier"]: t for t in schedule_trips}

    mid_stop = stops[1]
    departures_resp = visitor.get(f"/api/core/v1/stops/{mid_stop.id}/departures?serviceDate={service_date.isoformat()}")
    assert departures_resp.status_code == 200
    departures = departures_resp.json()["departures"]
    # Stop departure board reorders by expected departure at S13-2:
    # 08:10 (T-EARLY-NORMAL), 08:30 cancelled (T-CANCELLED), 08:35 (T-LATE-NORMAL), 08:37 delayed (T-DELAYED).
    assert [d["publicIdentifier"] for d in departures] == [
        "T-EARLY-NORMAL",
        "T-CANCELLED",
        "T-LATE-NORMAL",
        "T-DELAYED",
    ]
    dep_by_id = {d["publicIdentifier"]: d for d in departures}

    # Normal trips preserve ON_TIME status, null delay, empty disruptions, and expected == scheduled times in both views.
    for normal_id in ("T-EARLY-NORMAL", "T-LATE-NORMAL"):
        sched_trip = sched_by_id[normal_id]
        dep_item = dep_by_id[normal_id]
        assert sched_trip["operationalStatus"] == "ON_TIME"
        assert sched_trip["delayMinutes"] is None
        assert sched_trip["disruptions"] == []
        for st in sched_trip["stopTimes"]:
            assert st["expectedArrivalTime"] == st["arrivalTime"]
            assert st["expectedDepartureTime"] == st["departureTime"]
            assert st["expectedArrivalDayOffset"] == st["arrivalDayOffset"]
            assert st["expectedDepartureDayOffset"] == st["departureDayOffset"]
            assert st["expectedArrivalAt"] == st["scheduledArrivalAt"]
            assert st["expectedDepartureAt"] == st["scheduledDepartureAt"]
        assert dep_item["operationalStatus"] == "ON_TIME"
        assert dep_item["delayMinutes"] is None
        assert dep_item["disruptions"] == []
        assert _timing_snapshot(dep_item) == _timing_snapshot(sched_trip["stopTimes"][1])

    # Delayed trip shifts expected times by +12m at every stop while keeping scheduled times unchanged.
    delayed_sched = sched_by_id["T-DELAYED"]
    delayed_dep = dep_by_id["T-DELAYED"]
    assert delayed_sched["operationalStatus"] == "DELAYED"
    assert delayed_sched["delayMinutes"] == 12
    assert [d["id"] for d in delayed_sched["disruptions"]] == [str(delay_disruption.id)]
    assert [(st["departureTime"], st["expectedDepartureTime"]) for st in delayed_sched["stopTimes"]] == [
        ("08:15:00", "08:27:00"),
        ("08:25:00", "08:37:00"),
        ("08:35:00", "08:47:00"),
    ]
    assert delayed_dep["operationalStatus"] == "DELAYED"
    assert delayed_dep["delayMinutes"] == 12
    assert [d["id"] for d in delayed_dep["disruptions"]] == [str(delay_disruption.id)]
    assert _timing_snapshot(delayed_dep) == _timing_snapshot(delayed_sched["stopTimes"][1])

    # Cancelled trip is marked CANCELLED and clears expected times to null across both views, keeping planned times.
    cancelled_sched = sched_by_id["T-CANCELLED"]
    cancelled_dep = dep_by_id["T-CANCELLED"]
    assert cancelled_sched["operationalStatus"] == "CANCELLED"
    assert cancelled_sched["delayMinutes"] is None
    assert [d["id"] for d in cancelled_sched["disruptions"]] == [str(cancel_disruption.id)]
    for st in cancelled_sched["stopTimes"]:
        assert st["expectedArrivalTime"] is None
        assert st["expectedArrivalDayOffset"] is None
        assert st["expectedDepartureTime"] is None
        assert st["expectedDepartureDayOffset"] is None
        assert st["expectedArrivalAt"] is None
        assert st["expectedDepartureAt"] is None
        assert st["scheduledDepartureAt"] is not None
    assert cancelled_dep["operationalStatus"] == "CANCELLED"
    assert cancelled_dep["delayMinutes"] is None
    assert [d["id"] for d in cancelled_dep["disruptions"]] == [str(cancel_disruption.id)]
    assert _timing_snapshot(cancelled_dep) == _timing_snapshot(cancelled_sched["stopTimes"][1])


@pytest.mark.django_db
@pytest.mark.req("FR-013")
def test_schedule_and_departure_views_share_midnight_rollover_diversion_and_schema() -> None:
    """Delay rollover past midnight, diversion/unquantified-delay handling, and OpenAPI schema stay aligned."""
    service_date = date(2026, 12, 11)
    line, stops, trips = _setup_published_corridor(
        line_code="L-FR13N",
        stop_codes=["S13N-1", "S13N-2"],
        service_date=service_date,
        trips_spec=[
            ("T-DIVERTED", time(22, 0), [0, 15]),
            ("T-UNQUANT-DELAY", time(23, 0), [0, 15]),
            ("T-NIGHT-DELAY", time(23, 50), [0, 20]),
        ],
    )
    author_id = uuid.uuid4()
    day_start = datetime(2026, 12, 11, 21, 0, tzinfo=UTC)
    day_end = datetime(2026, 12, 12, 2, 0, tzinfo=UTC)

    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DIVERSION.value,
        title="Evening bridge diversion",
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips["T-DIVERTED"].id],
    )
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Unquantified evening delay",
        delay_minutes=None,
        effective_from=day_start,
        effective_to=day_end,
        trip_ids=[trips["T-UNQUANT-DELAY"].id],
    )
    night_start, _, _ = materialize_service_instant(service_date, time(23, 50), 0)
    register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Late night delay past midnight",
        delay_minutes=15,
        effective_from=night_start - timedelta(minutes=10),
        effective_to=night_start + timedelta(minutes=60),
        trip_ids=[trips["T-NIGHT-DELAY"].id],
    )

    visitor = APIClient()
    sched_by_id = {
        t["publicIdentifier"]: t
        for t in visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={service_date.isoformat()}").json()[
            "trips"
        ]
    }
    dep_by_id = {
        d["publicIdentifier"]: d
        for d in visitor.get(
            f"/api/core/v1/stops/{stops[0].id}/departures?serviceDate={service_date.isoformat()}"
        ).json()["departures"]
    }

    # Diverted and unquantified-delay trips retain planned times as expected times in both views.
    for trip_id, expected_status in (("T-DIVERTED", "DIVERTED"), ("T-UNQUANT-DELAY", "DELAYED")):
        st0 = sched_by_id[trip_id]["stopTimes"][0]
        assert sched_by_id[trip_id]["operationalStatus"] == expected_status
        assert sched_by_id[trip_id]["delayMinutes"] is None
        assert dep_by_id[trip_id]["operationalStatus"] == expected_status
        assert _timing_snapshot(dep_by_id[trip_id]) == _timing_snapshot(st0)
        assert st0["expectedDepartureTime"] == st0["departureTime"]

    # Late-night +15m delay rolls expected times across midnight with dayOffset == 1 in both views.
    night_stop_time = sched_by_id["T-NIGHT-DELAY"]["stopTimes"][0]
    assert night_stop_time["departureTime"] == "23:50:00"
    assert night_stop_time["departureDayOffset"] == 0
    assert night_stop_time["expectedDepartureTime"] == "00:05:00"
    assert night_stop_time["expectedDepartureDayOffset"] == 1
    assert night_stop_time["scheduledDepartureAt"] == "2026-12-11T23:50:00Z"
    assert night_stop_time["expectedDepartureAt"] == "2026-12-12T00:05:00Z"
    assert _timing_snapshot(dep_by_id["T-NIGHT-DELAY"]) == _timing_snapshot(night_stop_time)

    # OpenAPI schema includes expected timing fields on LineScheduleStopTimeResponse and StopDepartureItemResponse.
    out = StringIO()
    call_command("spectacular", "--format", "openapi-json", stdout=out)
    schemas = json.loads(out.getvalue())["components"]["schemas"]
    for schema_name in ("LineScheduleStopTimeResponse", "StopDepartureItemResponse"):
        props = schemas[schema_name]["properties"]
        for field in (
            "expectedArrivalTime",
            "expectedArrivalDayOffset",
            "expectedDepartureTime",
            "expectedDepartureDayOffset",
            "expectedArrivalAt",
            "expectedDepartureAt",
        ):
            assert field in props
