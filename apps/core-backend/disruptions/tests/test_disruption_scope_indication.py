"""Tests verifying disruption scope indication across lines, stops, trips, and operating periods (FR-012)."""

import json
import uuid
from datetime import UTC, date, datetime, time
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from disruptions.models import Disruption
from disruptions.services import close_disruption, register_disruption
from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import ScheduledTrip, ScheduleVariant
from schedules.selectors import materialize_service_instant
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule


class _FixedClock:
    """Deterministic clock stub for checking PLANNED/ACTIVE status resolution."""

    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


def _create_line_with_stops(
    *,
    code: str,
    stops: list[Stop],
) -> tuple[Line, RoutePattern, list[uuid.UUID]]:
    """Create an active line with one published directional route pattern."""
    line = Line.objects.create(code=code, name=f"Line {code}")
    pattern = set_line_pattern_stops(
        line,
        direction_label="Outbound",
        stop_ids=[stop.id for stop in stops],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    return line, pattern, pattern_stop_ids


def _publish_trips_for_date(
    *,
    line: Line,
    pattern: RoutePattern,
    pattern_stop_ids: list[uuid.UUID],
    service_date: date,
    trips_spec: list[tuple[str, time, list[int]]],
) -> dict[str, ScheduledTrip]:
    """Create and publish dated trips for a single service day."""
    schedule = create_schedule(
        line=line,
        name=f"{line.code} Schedule",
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
    return trips


def _ids(items: list[dict[str, object]]) -> list[str]:
    """Extract string disruption IDs in response order."""
    return [str(item["id"]) for item in items]


def _by_key(items: list[dict[str, object]], key: str) -> dict[str, dict[str, object]]:
    """Index response dictionaries by a unique field value."""
    return {str(item[key]): item for item in items}


@pytest.mark.django_db
@pytest.mark.req("FR-012")
def test_line_stop_and_trip_scopes_mark_affected_targets_and_exclude_unrelated_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service_date = date(2026, 12, 10)
    clock = _FixedClock(datetime(2026, 12, 10, 8, 0, tzinfo=UTC))
    monkeypatch.setattr("disruptions.api.views.default_clock", clock)
    monkeypatch.setattr("network.api.views.default_clock", clock)
    monkeypatch.setattr("schedules.api.views.default_clock", clock)

    stop_a1 = Stop.objects.create(code="S12-A1", name="Alpha Origin")
    stop_shared = Stop.objects.create(code="S12-SH", name="Shared Hub")
    stop_b2 = Stop.objects.create(code="S12-B2", name="Beta Terminus")
    stop_unrelated = Stop.objects.create(code="S12-UN", name="Unrelated Stop")

    line_a, pattern_a, ps_a = _create_line_with_stops(code="L12-A", stops=[stop_a1, stop_shared])
    line_b, pattern_b, ps_b = _create_line_with_stops(code="L12-B", stops=[stop_shared, stop_b2])
    line_unrelated, _, _ = _create_line_with_stops(code="L12-UN", stops=[stop_unrelated])

    trips_a = _publish_trips_for_date(
        line=line_a,
        pattern=pattern_a,
        pattern_stop_ids=ps_a,
        service_date=service_date,
        trips_spec=[
            ("TA-0800", time(8, 0), [0, 25]),
            ("TA-1000", time(10, 0), [0, 25]),
        ],
    )
    trips_b = _publish_trips_for_date(
        line=line_b,
        pattern=pattern_b,
        pattern_stop_ids=ps_b,
        service_date=service_date,
        trips_spec=[
            ("TB-0800", time(8, 0), [0, 25]),
            ("TB-1400", time(14, 0), [0, 25]),
        ],
    )

    author_id = uuid.uuid4()
    morning_start, _, _ = materialize_service_instant(service_date, time(7, 0), 0)
    morning_end, _, _ = materialize_service_instant(service_date, time(12, 0), 0)

    line_disruption = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Signal delay on L12-A",
        delay_minutes=7,
        effective_from=morning_start,
        effective_to=morning_end,
        line_ids=[line_a.id],
        clock=clock,
    )
    stop_disruption = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Platform access works at Alpha Origin",
        effective_from=morning_start,
        effective_to=morning_end,
        stop_ids=[stop_a1.id],
        clock=clock,
    )
    trip_disruption = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Onboard inspection on TB-0800",
        effective_from=morning_start,
        effective_to=morning_end,
        trip_ids=[trips_b["TB-0800"].id],
        clock=clock,
    )

    line_d_id = str(line_disruption.id)
    stop_d_id = str(stop_disruption.id)
    trip_d_id = str(trip_disruption.id)

    visitor = APIClient()

    # 1. Line list & ordered stops reflect only direct line/stop scopes.
    lines_by_code = _by_key(visitor.get("/api/core/v1/lines").json()["results"], "code")
    assert _ids(lines_by_code["L12-A"]["disruptions"]) == [line_d_id]
    assert lines_by_code["L12-B"]["disruptions"] == []
    assert lines_by_code["L12-UN"]["disruptions"] == []

    stops_by_code = _by_key(visitor.get("/api/core/v1/stops").json()["results"], "code")
    assert _ids(stops_by_code["S12-A1"]["disruptions"]) == [stop_d_id]
    assert stops_by_code["S12-SH"]["disruptions"] == []
    assert stops_by_code["S12-B2"]["disruptions"] == []
    assert stops_by_code["S12-UN"]["disruptions"] == []

    line_a_stops = visitor.get(f"/api/core/v1/lines/{line_a.id}/stops").json()
    assert _ids(line_a_stops["disruptions"]) == [line_d_id]
    assert _ids(line_a_stops["patterns"][0]["stops"][0]["disruptions"]) == [stop_d_id]
    assert line_a_stops["patterns"][0]["stops"][1]["disruptions"] == []

    # 2. Line schedules indicate line-scoped disruption at line level and inherited/direct disruptions on trips.
    sched_a = visitor.get(f"/api/core/v1/lines/{line_a.id}/schedule?serviceDate={service_date.isoformat()}").json()
    assert _ids(sched_a["disruptions"]) == [line_d_id]
    sched_a_trips = _by_key(sched_a["trips"], "publicIdentifier")
    assert set(_ids(sched_a_trips["TA-0800"]["disruptions"])) == {line_d_id, stop_d_id}
    assert set(_ids(sched_a_trips["TA-1000"]["disruptions"])) == {line_d_id, stop_d_id}

    sched_b = visitor.get(f"/api/core/v1/lines/{line_b.id}/schedule?serviceDate={service_date.isoformat()}").json()
    assert sched_b["disruptions"] == []
    sched_b_trips = _by_key(sched_b["trips"], "publicIdentifier")
    # Trip-only OTHER disruption keeps operationalStatus ON_TIME while indicating the disruption on the trip.
    assert sched_b_trips["TB-0800"]["operationalStatus"] == "ON_TIME"
    assert _ids(sched_b_trips["TB-0800"]["disruptions"]) == [trip_d_id]
    assert sched_b_trips["TB-1400"]["disruptions"] == []

    # 3. Stop departure boards indicate stop-level disruption on affected stop and trip-level disruptions per departure.
    dep_a1 = visitor.get(f"/api/core/v1/stops/{stop_a1.id}/departures?serviceDate={service_date.isoformat()}").json()
    assert _ids(dep_a1["disruptions"]) == [stop_d_id]
    assert set(_ids(dep_a1["departures"][0]["disruptions"])) == {line_d_id, stop_d_id}

    dep_shared = visitor.get(
        f"/api/core/v1/stops/{stop_shared.id}/departures?serviceDate={service_date.isoformat()}"
    ).json()
    assert dep_shared["disruptions"] == []
    dep_by_trip = _by_key(dep_shared["departures"], "publicIdentifier")
    assert set(_ids(dep_by_trip["TA-0800"]["disruptions"])) == {line_d_id, stop_d_id}
    assert set(_ids(dep_by_trip["TA-1000"]["disruptions"])) == {line_d_id, stop_d_id}
    assert _ids(dep_by_trip["TB-0800"]["disruptions"]) == [trip_d_id]
    assert dep_by_trip["TB-1400"]["disruptions"] == []

    # 4. Passenger /disruptions endpoint confirms per-scope queries exclude unrelated entities.
    for query, expected_ids in (
        ({"lineId": str(line_a.id)}, {line_d_id}),
        ({"lineId": str(line_unrelated.id)}, set()),
        ({"stopId": str(stop_a1.id)}, {stop_d_id}),
        ({"stopId": str(stop_unrelated.id)}, set()),
        ({"tripId": str(trips_a["TA-0800"].id)}, set()),
        ({"tripId": str(trips_b["TB-0800"].id)}, {trip_d_id}),
        ({"tripId": str(trips_b["TB-1400"].id)}, set()),
    ):
        res = visitor.get("/api/core/v1/disruptions", query)
        assert res.status_code == 200
        assert {item["id"] for item in res.json()["results"]} == expected_ids


@pytest.mark.django_db
@pytest.mark.req("FR-012")
def test_operating_period_and_network_wide_scope_boundaries_and_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = _FixedClock(datetime(2026, 12, 10, 12, 0, tzinfo=UTC))
    monkeypatch.setattr("disruptions.api.views.default_clock", clock)
    monkeypatch.setattr("network.api.views.default_clock", clock)
    monkeypatch.setattr("schedules.api.views.default_clock", clock)

    target_date = date(2026, 12, 11)
    next_date = date(2026, 12, 12)

    stop_1 = Stop.objects.create(code="S12-P1", name="Period Stop 1")
    stop_2 = Stop.objects.create(code="S12-P2", name="Period Stop 2")
    line, pattern, ps_ids = _create_line_with_stops(code="L12-P", stops=[stop_1, stop_2])

    # Create weekly schedule covering both 2026-12-11 (Fri=5) and 2026-12-12 (Sat=6).
    schedule = create_schedule(
        line=line,
        name="Period Test Schedule",
        valid_from=target_date,
        valid_to=next_date,
        variants=[
            VariantSpec(
                code="ALL",
                name="Fri and Sat",
                condition_type=ScheduleVariant.ConditionType.WEEKLY.value,
                weekdays=[target_date.isoweekday(), next_date.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code="ALL")
    trip_ids: dict[str, ScheduledTrip] = {}
    for public_id, start_t in (("TP-0700", time(7, 0)), ("TP-0930", time(9, 30)), ("TP-1100", time(11, 0))):
        trip_ids[public_id] = create_scheduled_trip(
            schedule,
            variant,
            pattern=pattern,
            public_identifier=public_id,
            start_time=start_t,
            stop_times=[
                StopTimeSpec(pattern_stop_id=ps_ids[0], arrival_offset_minutes=0, departure_offset_minutes=0),
                StopTimeSpec(pattern_stop_id=ps_ids[1], arrival_offset_minutes=30, departure_offset_minutes=30),
            ],
        )
    publish_schedule(schedule)

    # Network-wide planned disruption spanning [09:00, 11:00) UTC on 2026-12-11.
    author_id = uuid.uuid4()
    period_start = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    period_end = datetime(2026, 12, 11, 11, 0, tzinfo=UTC)
    net_disruption = register_disruption(
        author_id=author_id,
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Network fare gate inspection",
        effective_from=period_start,
        effective_to=period_end,
        clock=clock,
    )
    net_id = str(net_disruption.id)

    visitor = APIClient()

    # Period filters on /lines and /stops include overlapping window and exclude disjoint adjacent window.
    inside = visitor.get(
        "/api/core/v1/lines",
        {"periodFrom": "2026-12-11T09:30:00Z", "periodTo": "2026-12-11T10:30:00Z"},
    ).json()["results"]
    assert _ids(_by_key(inside, "code")["L12-P"]["disruptions"]) == [net_id]
    assert _by_key(inside, "code")["L12-P"]["disruptions"][0]["status"] == "PLANNED"

    after_end = visitor.get(
        "/api/core/v1/stops",
        {"periodFrom": "2026-12-11T11:00:00Z", "periodTo": "2026-12-11T13:00:00Z"},
    ).json()["results"]
    assert _by_key(after_end, "code")["S12-P1"]["disruptions"] == []

    # On 2026-12-11: line, stop, and intersecting trip TP-0930 reflect the network-wide disruption;
    # TP-0700 (before) and TP-1100 (exact exclusive end boundary) do not.
    sched_day = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={target_date.isoformat()}").json()
    assert _ids(sched_day["disruptions"]) == [net_id]
    assert sched_day["disruptions"][0]["status"] == "PLANNED"
    day_trips = _by_key(sched_day["trips"], "publicIdentifier")
    assert day_trips["TP-0700"]["disruptions"] == []
    assert _ids(day_trips["TP-0930"]["disruptions"]) == [net_id]
    assert day_trips["TP-1100"]["disruptions"] == []

    dep_day = visitor.get(f"/api/core/v1/stops/{stop_1.id}/departures?serviceDate={target_date.isoformat()}").json()
    assert _ids(dep_day["disruptions"]) == [net_id]
    dep_trips = _by_key(dep_day["departures"], "publicIdentifier")
    assert dep_trips["TP-0700"]["disruptions"] == []
    assert _ids(dep_trips["TP-0930"]["disruptions"]) == [net_id]
    assert dep_trips["TP-1100"]["disruptions"] == []

    # On non-overlapping service date 2026-12-12: line, stop, and all trips are unaffected.
    sched_next = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={next_date.isoformat()}").json()
    assert sched_next["disruptions"] == []
    assert all(trip["disruptions"] == [] for trip in sched_next["trips"])

    dep_next = visitor.get(f"/api/core/v1/stops/{stop_1.id}/departures?serviceDate={next_date.isoformat()}").json()
    assert dep_next["disruptions"] == []
    assert all(item["disruptions"] == [] for item in dep_next["departures"])

    # Closing clears indicators everywhere.
    close_disruption(disruption_id=net_disruption.id, actor_id=author_id, clock=clock)
    closed_sched = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={target_date.isoformat()}").json()
    assert closed_sched["disruptions"] == []
    assert all(trip["disruptions"] == [] for trip in closed_sched["trips"])

    # OpenAPI schema documents disruptions across line schedule and stop departure schemas with zero warnings.
    output = StringIO()
    call_command("spectacular", format="openapi-json", validate=True, fail_on_warn=True, stdout=output)
    schemas = json.loads(output.getvalue())["components"]["schemas"]
    assert "disruptions" in schemas["LineScheduleResponse"]["properties"]
    assert "disruptions" in schemas["LineScheduleTripResponse"]["properties"]
    assert "disruptions" in schemas["StopDeparturesResponse"]["properties"]
    assert "disruptions" in schemas["StopDepartureItemResponse"]["properties"]
