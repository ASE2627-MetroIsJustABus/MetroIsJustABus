"""Tests for showing published line schedules, planned trips, and stop times (FR-004)."""

import uuid
from datetime import date, time
from typing import Any

import pytest
from rest_framework.test import APIClient

from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant
from schedules.selectors import materialize_service_instant
from schedules.services import (
    StopTimeSpec,
    VariantSpec,
    create_schedule,
    create_scheduled_trip,
    publish_schedule,
    revise_schedule,
    update_scheduled_trip,
)


def _line_schedule_url(line_id: uuid.UUID) -> str:
    """Build the public line schedule endpoint URL."""
    return f"/api/core/v1/lines/{line_id}/schedule"


def _create_line_with_bidirectional_patterns() -> tuple[
    Line, RoutePattern, RoutePattern, list[Stop], list[uuid.UUID], list[uuid.UUID]
]:
    """Create an active line with three stops and outbound/inbound route patterns."""
    line = Line.objects.create(code="L-FR004", name="Published Timetable Line")
    stops = [
        Stop.objects.create(code="FR4-A", name="Central Station"),
        Stop.objects.create(code="FR4-B", name="Midtown"),
        Stop.objects.create(code="FR4-C", name="Harbor Terminal"),
    ]
    outbound = set_line_pattern_stops(
        line,
        direction_label="Central -> Harbor",
        stop_ids=[s.id for s in stops],
    )
    inbound = set_line_pattern_stops(
        line,
        direction_label="Harbor -> Central",
        stop_ids=[s.id for s in reversed(stops)],
    )
    out_ps_ids = list(outbound.pattern_stops.order_by("position").values_list("id", flat=True))
    in_ps_ids = list(inbound.pattern_stops.order_by("position").values_list("id", flat=True))
    return line, outbound, inbound, stops, out_ps_ids, in_ps_ids


def _assert_stop_time_matches_persisted(
    displayed_st: dict[str, Any],
    persisted_st: Any,
    *,
    trip: ScheduledTrip,
    service_date: date,
) -> None:
    """Compare one displayed stop time payload against its persisted StopTime record."""
    arr_utc, arr_local, arr_day = materialize_service_instant(
        service_date,
        trip.start_time,
        persisted_st.arrival_offset_minutes,
    )
    dep_utc, dep_local, dep_day = materialize_service_instant(
        service_date,
        trip.start_time,
        persisted_st.departure_offset_minutes,
    )
    assert displayed_st["id"] == str(persisted_st.id)
    assert displayed_st["patternStopId"] == str(persisted_st.pattern_stop_id)
    assert displayed_st["position"] == persisted_st.pattern_stop.position
    assert displayed_st["stopId"] == str(persisted_st.pattern_stop.stop_id)
    assert displayed_st["stopCode"] == persisted_st.pattern_stop.stop.code
    assert displayed_st["stopName"] == persisted_st.pattern_stop.stop.name
    assert displayed_st["arrivalOffsetMinutes"] == persisted_st.arrival_offset_minutes
    assert displayed_st["departureOffsetMinutes"] == persisted_st.departure_offset_minutes
    assert displayed_st["arrivalTime"] == arr_local
    assert displayed_st["arrivalDayOffset"] == arr_day
    assert displayed_st["departureTime"] == dep_local
    assert displayed_st["departureDayOffset"] == dep_day
    assert displayed_st["scheduledArrivalAt"] == arr_utc.isoformat().replace("+00:00", "Z")
    assert displayed_st["scheduledDepartureAt"] == dep_utc.isoformat().replace("+00:00", "Z")


def _assert_trip_matches_persisted(
    displayed_trip: dict[str, Any],
    persisted_trip: ScheduledTrip,
    *,
    service_date: date,
) -> None:
    """Compare one displayed trip and all of its stop times against the persisted ScheduledTrip."""
    assert displayed_trip["id"] == str(persisted_trip.id)
    assert displayed_trip["publicIdentifier"] == persisted_trip.public_identifier
    assert displayed_trip["patternId"] == str(persisted_trip.pattern_id)
    assert displayed_trip["directionLabel"] == persisted_trip.pattern.direction_label
    assert displayed_trip["startTime"] == persisted_trip.start_time.strftime("%H:%M:%S")

    persisted_stop_times = list(
        persisted_trip.stop_times.select_related("pattern_stop__stop").order_by("pattern_stop__position", "id")
    )
    assert len(displayed_trip["stopTimes"]) == len(persisted_stop_times)
    for displayed_st, persisted_st in zip(displayed_trip["stopTimes"], persisted_stop_times, strict=True):
        _assert_stop_time_matches_persisted(
            displayed_st,
            persisted_st,
            trip=persisted_trip,
            service_date=service_date,
        )


def _assert_schedule_matches_persisted(
    body: dict[str, Any],
    *,
    schedule: Schedule,
    variant: ScheduleVariant,
    service_date: date,
) -> None:
    """Compare every displayed trip and stop time in the response with the persisted schedule fixture."""
    assert body["lineId"] == str(schedule.line_id)
    assert body["serviceDate"] == service_date.isoformat()
    assert body["schedule"] is not None
    assert body["schedule"]["id"] == str(schedule.id)
    assert body["schedule"]["revision"] == schedule.revision
    assert body["schedule"]["status"] == Schedule.Status.PUBLISHED
    assert body["variant"] is not None
    assert body["variant"]["id"] == str(variant.id)

    persisted_trips = list(
        variant.trips.filter(status=ScheduledTrip.Status.ACTIVE)
        .select_related("pattern")
        .order_by("start_time", "public_identifier", "id")
    )
    assert len(body["trips"]) == len(persisted_trips)
    for displayed_trip, persisted_trip in zip(body["trips"], persisted_trips, strict=True):
        _assert_trip_matches_persisted(displayed_trip, persisted_trip, service_date=service_date)


@pytest.mark.django_db
@pytest.mark.req("FR-004")
def test_published_schedule_shows_every_trip_and_stop_time_matching_persisted_fixture() -> None:
    """Public line schedule displays all planned trips and stop times only after publication."""
    line, outbound, inbound, _stops, out_ps_ids, in_ps_ids = _create_line_with_bidirectional_patterns()
    service_date = date(2026, 6, 8)  # Monday in Europe/Lisbon (UTC+1)

    schedule = create_schedule(
        line=line,
        name="Summer Service",
        valid_from=date(2026, 6, 1),
        valid_to=date(2026, 8, 31),
        variants=[
            VariantSpec(
                code="WEEKDAYS",
                name="Weekday",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[1, 2, 3, 4, 5],
            )
        ],
    )
    variant = schedule.variants.get()

    create_scheduled_trip(
        schedule,
        variant,
        pattern=outbound,
        public_identifier="FR4-0800",
        start_time=time(8, 0),
        stop_times=[
            StopTimeSpec(out_ps_ids[0], 0, 0),
            StopTimeSpec(out_ps_ids[1], 12, 13),
            StopTimeSpec(out_ps_ids[2], 25, 25),
        ],
    )
    create_scheduled_trip(
        schedule,
        variant,
        pattern=inbound,
        public_identifier="FR4-2350",
        start_time=time(23, 50),
        stop_times=[
            StopTimeSpec(in_ps_ids[0], 0, 0),
            StopTimeSpec(in_ps_ids[1], 15, 16),
            StopTimeSpec(in_ps_ids[2], 30, 30),
        ],
    )

    anonymous = APIClient()
    draft_resp = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate={service_date.isoformat()}")
    assert draft_resp.status_code == 200
    assert draft_resp.json()["schedule"] is None
    assert draft_resp.json()["variant"] is None
    assert draft_resp.json()["trips"] == []

    published = publish_schedule(schedule)
    pub_resp = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate={service_date.isoformat()}")
    assert pub_resp.status_code == 200
    _assert_schedule_matches_persisted(
        pub_resp.json(),
        schedule=published,
        variant=variant,
        service_date=service_date,
    )


@pytest.mark.django_db
@pytest.mark.req("FR-004")
def test_unpublished_draft_revision_never_leaks_and_changed_service_updates_displayed_times() -> None:
    """Draft revisions remain hidden while published; publishing a changed service updates displayed times."""
    line, outbound, _inbound, _stops, out_ps_ids, _in_ps_ids = _create_line_with_bidirectional_patterns()
    service_date = date(2026, 6, 9)  # Tuesday

    rev1 = create_schedule(
        line=line,
        name="Baseline Service",
        valid_from=date(2026, 6, 1),
        valid_to=date(2026, 8, 31),
        variants=[
            VariantSpec(
                code="WEEKDAYS",
                name="Weekday",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[1, 2, 3, 4, 5],
            )
        ],
    )
    rev1_variant = rev1.variants.get()
    create_scheduled_trip(
        rev1,
        rev1_variant,
        pattern=outbound,
        public_identifier="FR4-REV1",
        start_time=time(7, 30),
        stop_times=[
            StopTimeSpec(out_ps_ids[0], 0, 0),
            StopTimeSpec(out_ps_ids[1], 10, 11),
            StopTimeSpec(out_ps_ids[2], 22, 22),
        ],
    )
    rev1 = publish_schedule(rev1)

    # Create a revised DRAFT and update the cloned trip (one changed service).
    rev2_draft = revise_schedule(rev1)
    rev2_variant = rev2_draft.variants.get()
    cloned_trip = rev2_variant.trips.get()
    update_scheduled_trip(
        rev2_draft,
        rev2_variant,
        cloned_trip,
        public_identifier="FR4-REV2-CHANGED",
        start_time=time(9, 15),
        stop_times=[
            StopTimeSpec(out_ps_ids[0], 0, 0),
            StopTimeSpec(out_ps_ids[1], 14, 15),
            StopTimeSpec(out_ps_ids[2], 28, 28),
        ],
    )

    anonymous = APIClient()
    while_draft = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate={service_date.isoformat()}")
    assert while_draft.status_code == 200
    while_draft_body = while_draft.json()
    _assert_schedule_matches_persisted(
        while_draft_body,
        schedule=rev1,
        variant=rev1_variant,
        service_date=service_date,
    )
    assert [t["publicIdentifier"] for t in while_draft_body["trips"]] == ["FR4-REV1"]

    # Publish the changed service and confirm every displayed trip/stop time matches revision 2.
    rev2_published = publish_schedule(rev2_draft, supersede_existing=True)
    after_publish = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate={service_date.isoformat()}")
    assert after_publish.status_code == 200
    after_publish_body = after_publish.json()
    _assert_schedule_matches_persisted(
        after_publish_body,
        schedule=rev2_published,
        variant=rev2_variant,
        service_date=service_date,
    )
    assert [t["publicIdentifier"] for t in after_publish_body["trips"]] == ["FR4-REV2-CHANGED"]


@pytest.mark.django_db
@pytest.mark.req("FR-004")
def test_inactive_or_unknown_line_schedule_returns_404() -> None:
    """Inactive or unknown lines do not expose a published schedule."""
    inactive_line = Line.objects.create(code="L-INACT", name="Inactive Line", status=Line.Status.INACTIVE)
    anonymous = APIClient()

    assert anonymous.get(_line_schedule_url(inactive_line.id)).status_code == 404
    assert anonymous.get(_line_schedule_url(uuid.uuid4())).status_code == 404
