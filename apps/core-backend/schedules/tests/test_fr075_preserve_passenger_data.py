"""Tests for FR-075: staff edits preserve passenger-used data and emit FR-069 notifications."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from metro_common.events import NetworkChangedV1, ScheduleChangedV1
from rest_framework.test import APIClient

from accounts.services import create_user_credentials
from disruptions.services import register_disruption
from network.models import Line, PatternStop, RoutePattern, Stop
from outbox.models import OutboxEvent
from schedules.models import Schedule, ScheduledTrip, StopTime
from schedules.services import (
    StopTimeSpec,
    VariantSpec,
    create_schedule,
    create_scheduled_trip,
    publish_schedule,
)

SERVICE_DATE = date(2026, 6, 10)  # Wednesday


def _staff_client() -> APIClient:
    """Create and authenticate a staff API client for network and schedule mutations."""
    email = f"staff-75-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    create_user_credentials(
        email=email,
        raw_password=password,
        full_name="Staff FR075",
        role="staff",
    )
    client = APIClient()
    login_resp = client.post("/api/core/v1/auth/login", {"email": email, "password": password}, format="json")
    assert login_resp.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['accessToken']}")
    return client


def _seed_published_line_and_trip(
    *,
    prefix: str,
) -> tuple[Line, Stop, Stop, Stop, RoutePattern, Schedule, ScheduledTrip]:
    """Seed an active line, three stops, a published pattern, and a published schedule with one active trip."""
    line = Line.objects.create(code=f"L{prefix}", name=f"Line {prefix}")
    stop_a = Stop.objects.create(code=f"S{prefix}A", name=f"Stop {prefix}A")
    stop_b = Stop.objects.create(code=f"S{prefix}B", name=f"Stop {prefix}B")
    stop_c = Stop.objects.create(code=f"S{prefix}C", name=f"Stop {prefix}C")
    pattern = RoutePattern.objects.create(line=line, direction_label="Outbound", revision=1)
    ps_a = PatternStop.objects.create(pattern=pattern, stop=stop_a, position=1)
    ps_b = PatternStop.objects.create(pattern=pattern, stop=stop_b, position=2)

    schedule = create_schedule(
        line=line,
        name=f"Timetable {prefix}",
        valid_from=date(2026, 6, 1),
        valid_to=date(2026, 6, 30),
        variants=[
            VariantSpec(
                code="DAILY",
                name="All Days",
                condition_type="WEEKLY",
                weekdays=[1, 2, 3, 4, 5, 6, 7],
            )
        ],
    )
    variant = schedule.variants.get()
    trip = create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier=f"{prefix}-100",
        start_time=time(9, 0),
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_a.id, arrival_offset_minutes=0, departure_offset_minutes=1),
            StopTimeSpec(pattern_stop_id=ps_b.id, arrival_offset_minutes=10, departure_offset_minutes=11),
        ],
    )
    published = publish_schedule(schedule)
    return line, stop_a, stop_b, stop_c, pattern, published, trip


@pytest.mark.django_db
@pytest.mark.req("FR-075")
@pytest.mark.req("FR-069")
def test_line_pattern_and_stop_edits_preserve_active_trips_and_emit_targets() -> None:
    """Editing a line's pattern, metadata, and stops preserves active published trips and notifies targets."""
    staff = _staff_client()
    visitor = APIClient()
    line, stop_a, stop_b, stop_c, pattern_v1, published, trip = _seed_published_line_and_trip(prefix="75A")

    now = datetime(2026, 6, 10, 8, 0, tzinfo=UTC)
    register_disruption(
        author_id=uuid.uuid4(),
        disruption_type="DELAY",
        title="Signal inspection",
        delay_minutes=5,
        effective_from=now - timedelta(hours=1),
        effective_to=now + timedelta(hours=4),
        stop_ids=[stop_b.id],
    )
    OutboxEvent.objects.all().delete()

    # 1. Publish pattern rev 2 ([stop_a, stop_c]), retiring rev 1 ([stop_a, stop_b]).
    pattern_resp = staff.put(
        f"/api/core/v1/staff/lines/{line.id}/patterns",
        {"directionLabel": "Outbound", "stopIds": [str(stop_a.id), str(stop_c.id)]},
        format="json",
    )
    assert pattern_resp.status_code == 200
    pattern_v1.refresh_from_db()
    assert pattern_v1.status == RoutePattern.Status.RETIRED
    assert PatternStop.objects.filter(pattern=pattern_v1).count() == 2

    # Published schedule & active trip still serve valid rev 1 stop times & disruption status.
    sched_resp = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={SERVICE_DATE.isoformat()}")
    assert sched_resp.status_code == 200
    sched_body = sched_resp.json()
    assert sched_body["schedule"]["id"] == str(published.id)
    assert len(sched_body["trips"]) == 1
    assert sched_body["trips"][0]["id"] == str(trip.id)
    assert sched_body["trips"][0]["operationalStatus"] == "DELAYED"
    assert [st["stopId"] for st in sched_body["trips"][0]["stopTimes"]] == [str(stop_a.id), str(stop_b.id)]

    dep_resp = visitor.get(f"/api/core/v1/stops/{stop_b.id}/departures?serviceDate={SERVICE_DATE.isoformat()}")
    assert dep_resp.status_code == 200
    assert [d["tripId"] for d in dep_resp.json()["departures"]] == [str(trip.id)]

    pattern_event = NetworkChangedV1.model_validate(OutboxEvent.objects.get().body["payload"])
    assert pattern_event.action == "PATTERN_UPDATED"
    assert set(pattern_event.stop_ids) == {str(stop_a.id), str(stop_b.id), str(stop_c.id)}
    assert pattern_event.trip_ids == [str(trip.id)]

    # 2. Rename the line: event includes stop_b still actively served by published schedule trips.
    OutboxEvent.objects.all().delete()
    line_patch = staff.patch(
        f"/api/core/v1/staff/lines/{line.id}",
        {"name": "Line 75A Express"},
        format="json",
    )
    assert line_patch.status_code == 200
    line_event = NetworkChangedV1.model_validate(OutboxEvent.objects.get().body["payload"])
    assert line_event.action == "UPDATED"
    assert ("STOP", str(stop_b.id)) in line_event.related_entities
    assert ("TRIP", str(trip.id)) in line_event.related_entities

    # 3. Deactivate stop_b: historical pattern/trip/stop-time rows stay intact and passengers still read schedule.
    OutboxEvent.objects.all().delete()
    deact_resp = staff.post(f"/api/core/v1/staff/stops/{stop_b.id}/deactivate")
    assert deact_resp.status_code == 200
    assert StopTime.objects.filter(scheduled_trip=trip, pattern_stop__stop=stop_b).exists()

    sched_after_stop_deact = visitor.get(
        f"/api/core/v1/lines/{line.id}/schedule?serviceDate={SERVICE_DATE.isoformat()}"
    )
    assert sched_after_stop_deact.status_code == 200
    assert [st["stopId"] for st in sched_after_stop_deact.json()["trips"][0]["stopTimes"]] == [
        str(stop_a.id),
        str(stop_b.id),
    ]

    stop_event = NetworkChangedV1.model_validate(OutboxEvent.objects.get().body["payload"])
    assert stop_event.entity_type == "STOP"
    assert stop_event.action == "DEACTIVATED"
    assert stop_event.line_ids == [str(line.id)]
    assert stop_event.trip_ids == [str(trip.id)]


@pytest.mark.django_db
@pytest.mark.req("FR-075")
@pytest.mark.req("FR-069")
def test_schedule_revision_lifecycle_protects_published_trips_until_valid_supersede() -> None:
    """In-place edits and invalid draft publishes leave published trips intact; supersede preserves rev 1 and notifies."""
    staff = _staff_client()
    visitor = APIClient()
    line, stop_a, stop_b, stop_c, _pattern_v1, published_v1, trip_v1 = _seed_published_line_and_trip(prefix="75B")

    # Update pattern to rev 2 ([stop_a, stop_c]).
    pattern_v2_resp = staff.put(
        f"/api/core/v1/staff/lines/{line.id}/patterns",
        {"directionLabel": "Outbound", "stopIds": [str(stop_a.id), str(stop_c.id)]},
        format="json",
    )
    assert pattern_v2_resp.status_code == 200
    pattern_v2_body: dict[str, Any] = pattern_v2_resp.json()["patterns"][0]
    pattern_v2_id = pattern_v2_body["id"]
    ps2_ids = [
        str(ps_id)
        for ps_id in PatternStop.objects.filter(pattern_id=pattern_v2_id)
        .order_by("position")
        .values_list("id", flat=True)
    ]
    OutboxEvent.objects.all().delete()

    # In-place mutation of published schedule or active trip is blocked cleanly.
    variant_v1_id = published_v1.variants.get().id
    assert (
        staff.patch(
            f"/api/core/v1/staff/schedules/{published_v1.id}/variants/{variant_v1_id}/trips/{trip_v1.id}",
            {"startTime": "10:00:00"},
            format="json",
        ).status_code
        == 409
    )
    assert OutboxEvent.objects.count() == 0

    # Revise into draft rev 2; failed publish (referencing retired pattern_v1) does not corrupt rev 1 or emit events.
    revise_resp = staff.post(f"/api/core/v1/staff/schedules/{published_v1.id}/revise")
    assert revise_resp.status_code == 201
    draft_v2 = revise_resp.json()
    draft_v2_id = draft_v2["id"]
    draft_var_id = draft_v2["variants"][0]["id"]

    draft_trips_resp = staff.get(
        f"/api/core/v1/staff/schedules/{draft_v2_id}/variants/{draft_var_id}/trips",
    )
    assert draft_trips_resp.status_code == 200
    trip_v2_id = draft_trips_resp.json()["results"][0]["id"]

    bad_publish = staff.post(
        f"/api/core/v1/staff/schedules/{draft_v2_id}/publish",
        {"supersedeExisting": True},
        format="json",
    )
    assert bad_publish.status_code == 422
    assert bad_publish.json()["error"]["code"] == "INACTIVE_NETWORK_REFERENCE"
    assert OutboxEvent.objects.count() == 0

    public_during_draft = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={SERVICE_DATE.isoformat()}")
    assert public_during_draft.status_code == 200
    assert public_during_draft.json()["schedule"]["id"] == str(published_v1.id)
    assert public_during_draft.json()["trips"][0]["id"] == str(trip_v1.id)

    # Update draft trip to pattern rev 2 and publish with supersedeExisting=True.
    update_trip_resp = staff.patch(
        f"/api/core/v1/staff/schedules/{draft_v2_id}/variants/{draft_var_id}/trips/{trip_v2_id}",
        {
            "patternId": pattern_v2_id,
            "startTime": "09:30:00",
            "stopTimes": [
                {"patternStopId": ps2_ids[0], "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 1},
                {"patternStopId": ps2_ids[1], "arrivalOffsetMinutes": 15, "departureOffsetMinutes": 16},
            ],
        },
        format="json",
    )
    assert update_trip_resp.status_code == 200
    assert OutboxEvent.objects.count() == 0

    publish_v2 = staff.post(
        f"/api/core/v1/staff/schedules/{draft_v2_id}/publish",
        {"supersedeExisting": True},
        format="json",
    )
    assert publish_v2.status_code == 200

    # Historical rev 1 and its original trip/stop times remain preserved; passenger view reflects rev 2.
    published_v1.refresh_from_db()
    trip_v1.refresh_from_db()
    assert published_v1.status == Schedule.Status.RETIRED
    assert trip_v1.status == ScheduledTrip.Status.ACTIVE
    assert StopTime.objects.filter(scheduled_trip=trip_v1).count() == 2

    public_after_publish = visitor.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={SERVICE_DATE.isoformat()}")
    assert public_after_publish.status_code == 200
    assert public_after_publish.json()["schedule"]["id"] == draft_v2_id
    assert public_after_publish.json()["trips"][0]["id"] == trip_v2_id

    events = [
        ScheduleChangedV1.model_validate(row.body["payload"])
        for row in OutboxEvent.objects.order_by("created_at", "id")
    ]
    assert [ev.action for ev in events] == ["SUPERSEDED", "PUBLISHED"]
    assert events[0].trip_ids == [str(trip_v1.id)]
    assert set(events[0].stop_ids) == {str(stop_a.id), str(stop_b.id)}
    assert events[1].trip_ids == [trip_v2_id]
    assert set(events[1].stop_ids) == {str(stop_a.id), str(stop_c.id)}
