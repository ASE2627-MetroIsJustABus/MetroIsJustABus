import json
import uuid
from datetime import date, time
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from network.models import Line, RoutePattern, Stop
from network.services import deactivate_stop, set_line_pattern_stops
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant, StopTime

LOGIN_URL = "/api/core/v1/auth/login"
STAFF_SCHEDULES_URL = "/api/core/v1/staff/schedules"


def _staff_schedule_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}"


def _staff_schedule_publish_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/publish"


def _staff_schedule_revise_url(schedule_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/revise"


def _staff_trips_url(schedule_id: uuid.UUID, variant_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}/trips"


def _staff_trip_detail_url(schedule_id: uuid.UUID, variant_id: uuid.UUID, trip_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}/trips/{trip_id}"


def _staff_trip_deactivate_url(schedule_id: uuid.UUID, variant_id: uuid.UUID, trip_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}/trips/{trip_id}/deactivate"


def _line_schedule_url(line_id: uuid.UUID) -> str:
    return f"/api/core/v1/lines/{line_id}/schedule"


def _stop_departures_url(stop_id: uuid.UUID) -> str:
    return f"/api/core/v1/stops/{stop_id}/departures"


def _signed_in_client(*, email: str, role: str) -> APIClient:
    password = "pass-staff-trips-1234"
    create_user_credentials(
        email=email,
        raw_password=password,
        full_name="Test Trip Operator",
        role=role,
    )
    client = APIClient()
    login_response = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert login_response.status_code == 200
    token = login_response.json()["accessToken"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def _create_draft_schedule_with_pattern() -> tuple[
    Line,
    RoutePattern,
    list[Stop],
    list[uuid.UUID],
    uuid.UUID,
    uuid.UUID,
]:
    line = Line.objects.create(code="L-TRP1", name="Trip Line 1")
    stop_a = Stop.objects.create(code="ST-A1", name="Alpha")
    stop_b = Stop.objects.create(code="ST-B1", name="Bravo")
    stop_c = Stop.objects.create(code="ST-C1", name="Charlie")
    pattern = set_line_pattern_stops(
        line,
        direction_label="Outbound",
        stop_ids=[stop_a.id, stop_b.id, stop_c.id],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    schedule = Schedule.objects.create(
        line=line,
        name="Annual Timetable",
        revision=1,
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 12, 31),
    )
    variant = ScheduleVariant.objects.create(
        schedule=schedule,
        code="WKDAY",
        name="Weekdays",
        condition_type=ScheduleVariant.ConditionType.WEEKLY,
        weekdays=[1, 2, 3, 4, 5],
    )
    return (line, pattern, [stop_a, stop_b, stop_c], pattern_stop_ids, schedule.id, variant.id)


@pytest.mark.django_db
@pytest.mark.req("FR-073")
def test_staff_trip_endpoints_enforce_role_and_crud_appears_in_schedule_and_departure_queries() -> None:
    line, pattern, stops, ps_ids, schedule_id, variant_id = _create_draft_schedule_with_pattern()
    trips_url = _staff_trips_url(schedule_id, variant_id)

    payload = {
        "patternId": str(pattern.id),
        "publicIdentifier": "T1-2350",
        "startTime": "23:50:00",
        "stopTimes": [
            {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 0},
            {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 15, "departureOffsetMinutes": 16},
            {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 30, "departureOffsetMinutes": 30},
        ],
    }

    anonymous = APIClient()
    assert anonymous.post(trips_url, payload, format="json").status_code == 401
    passenger = _signed_in_client(email="pax-trips@example.com", role=RoleAssignment.Role.PASSENGER)
    assert passenger.post(trips_url, payload, format="json").status_code == 403

    staff = _signed_in_client(email="staff-trips@example.com", role=RoleAssignment.Role.STAFF)
    create_resp = staff.post(trips_url, payload, format="json")
    assert create_resp.status_code == 201
    trip_body = create_resp.json()
    trip_id = uuid.UUID(trip_body["id"])
    assert trip_body["publicIdentifier"] == "T1-2350"
    assert [st["position"] for st in trip_body["stopTimes"]] == [1, 2, 3]
    assert trip_body["stopTimes"][2]["arrivalTime"] == "00:20:00"
    assert trip_body["stopTimes"][2]["arrivalDayOffset"] == 1

    # Draft changes are visible in staff schedule and trip queries, not public published queries yet.
    staff_schedule = staff.get(_staff_schedule_url(schedule_id)).json()
    assert len(staff_schedule["variants"][0]["trips"]) == 1
    assert staff.get(trips_url).json()["results"][0]["id"] == str(trip_id)

    draft_public = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate=2026-06-08").json()
    assert draft_public["schedule"] is None
    assert draft_public["trips"] == []

    # Publish schedule and query line schedule and stop departures on winter vs summer Lisbon dates.
    pub_resp = staff.post(_staff_schedule_publish_url(schedule_id), {}, format="json")
    assert pub_resp.status_code == 200

    summer_schedule = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate=2026-06-08")
    assert summer_schedule.status_code == 200
    summer_body = summer_schedule.json()
    assert len(summer_body["trips"]) == 1
    mid_stop = summer_body["trips"][0]["stopTimes"][1]
    assert mid_stop["departureTime"] == "00:06:00"
    assert mid_stop["departureDayOffset"] == 1
    # In June (WEST = UTC+1), 2026-06-09 00:06:00 local == 2026-06-08T23:06:00Z.
    assert mid_stop["scheduledDepartureAt"] == "2026-06-08T23:06:00Z"

    winter_departures = anonymous.get(f"{_stop_departures_url(stops[1].id)}?serviceDate=2026-01-12")
    assert winter_departures.status_code == 200
    dep_items = winter_departures.json()["departures"]
    assert len(dep_items) == 1
    assert dep_items[0]["publicIdentifier"] == "T1-2350"
    # In January (WET = UTC+0), 2026-01-13 00:06:00 local == 2026-01-13T00:06:00Z.
    assert dep_items[0]["scheduledDepartureAt"] == "2026-01-13T00:06:00Z"

    # Published schedule trips cannot be edited in place; staff revise, edit, and supersede.
    blocked_patch = staff.patch(
        _staff_trip_detail_url(schedule_id, variant_id, trip_id),
        {"startTime": "23:45:00"},
        format="json",
    )
    assert blocked_patch.status_code == 409
    assert blocked_patch.json()["error"]["code"] == "SCHEDULE_NOT_EDITABLE"

    revise_resp = staff.post(_staff_schedule_revise_url(schedule_id), {}, format="json")
    assert revise_resp.status_code == 201
    rev2 = revise_resp.json()
    rev2_id = uuid.UUID(rev2["id"])
    rev2_variant_id = uuid.UUID(rev2["variants"][0]["id"])
    rev2_trip_id = uuid.UUID(rev2["variants"][0]["trips"][0]["id"])

    edit_resp = staff.patch(
        _staff_trip_detail_url(rev2_id, rev2_variant_id, rev2_trip_id),
        {
            "publicIdentifier": "T1-0830",
            "startTime": "08:30:00",
            "stopTimes": [
                {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 1},
                {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 10, "departureOffsetMinutes": 12},
                {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 25, "departureOffsetMinutes": 25},
            ],
        },
        format="json",
    )
    assert edit_resp.status_code == 200
    assert edit_resp.json()["stopTimes"][1]["departureTime"] == "08:42:00"

    pub2_resp = staff.post(_staff_schedule_publish_url(rev2_id), {"supersedeExisting": True}, format="json")
    assert pub2_resp.status_code == 200

    updated_departures = anonymous.get(f"{_stop_departures_url(stops[1].id)}?serviceDate=2026-06-08").json()
    assert len(updated_departures["departures"]) == 1
    assert updated_departures["departures"][0]["publicIdentifier"] == "T1-0830"
    assert updated_departures["departures"][0]["departureTime"] == "08:42:00"

    # Soft-deactivating a trip in a new draft removes it from active schedule and departure queries.
    rev3 = staff.post(_staff_schedule_revise_url(rev2_id), {}, format="json").json()
    rev3_id = uuid.UUID(rev3["id"])
    rev3_variant_id = uuid.UUID(rev3["variants"][0]["id"])
    rev3_trip_id = uuid.UUID(rev3["variants"][0]["trips"][0]["id"])
    deact_resp = staff.post(_staff_trip_deactivate_url(rev3_id, rev3_variant_id, rev3_trip_id), {}, format="json")
    assert deact_resp.status_code == 200
    assert deact_resp.json()["status"] == "INACTIVE"
    pub3_resp = staff.post(_staff_schedule_publish_url(rev3_id), {"supersedeExisting": True}, format="json")
    assert pub3_resp.status_code == 200

    after_deact = anonymous.get(f"{_stop_departures_url(stops[1].id)}?serviceDate=2026-06-08").json()
    assert after_deact["departures"] == []


@pytest.mark.django_db
@pytest.mark.req("FR-073")
@pytest.mark.req("FR-074")
def test_trip_validation_rejects_unordered_stop_times_wrong_line_and_inactive_network() -> None:
    _, pattern, stops, ps_ids, schedule_id, variant_id = _create_draft_schedule_with_pattern()
    staff = _signed_in_client(email="staff-trips-val@example.com", role=RoleAssignment.Role.STAFF)
    trips_url = _staff_trips_url(schedule_id, variant_id)

    # Departure earlier than arrival at stop 2.
    bad_dwell = staff.post(
        trips_url,
        {
            "patternId": str(pattern.id),
            "publicIdentifier": "BAD-DWELL",
            "startTime": "09:00:00",
            "stopTimes": [
                {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 0},
                {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 10, "departureOffsetMinutes": 9},
                {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 20, "departureOffsetMinutes": 20},
            ],
        },
        format="json",
    )
    assert bad_dwell.status_code == 422
    assert bad_dwell.json()["error"]["code"] == "INVALID_STOP_TIME_ORDER"

    # Stop 3 arrives earlier than stop 2 departs.
    bad_order = staff.post(
        trips_url,
        {
            "patternId": str(pattern.id),
            "publicIdentifier": "BAD-ORDER",
            "startTime": "09:00:00",
            "stopTimes": [
                {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 5},
                {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 15, "departureOffsetMinutes": 16},
                {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 12, "departureOffsetMinutes": 12},
            ],
        },
        format="json",
    )
    assert bad_order.status_code == 422
    assert bad_order.json()["error"]["code"] == "INVALID_STOP_TIME_ORDER"

    # Missing stop from route pattern.
    missing_stop = staff.post(
        trips_url,
        {
            "patternId": str(pattern.id),
            "publicIdentifier": "MISSING-STOP",
            "startTime": "09:00:00",
            "stopTimes": [
                {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 0},
                {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 10, "departureOffsetMinutes": 10},
            ],
        },
        format="json",
    )
    assert missing_stop.status_code == 422
    assert missing_stop.json()["error"]["code"] == "INVALID_STOP_TIME_ORDER"

    # Route pattern belonging to another line.
    other_line = Line.objects.create(code="L-OTHER", name="Other Line")
    other_pattern = set_line_pattern_stops(
        other_line,
        direction_label="Inbound",
        stop_ids=[stops[2].id, stops[1].id, stops[0].id],
    )
    other_ps_ids = list(other_pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    wrong_line = staff.post(
        trips_url,
        {
            "patternId": str(other_pattern.id),
            "publicIdentifier": "WRONG-LINE",
            "startTime": "09:00:00",
            "stopTimes": [
                {"patternStopId": str(other_ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 0},
                {"patternStopId": str(other_ps_ids[1]), "arrivalOffsetMinutes": 5, "departureOffsetMinutes": 5},
                {"patternStopId": str(other_ps_ids[2]), "arrivalOffsetMinutes": 10, "departureOffsetMinutes": 10},
            ],
        },
        format="json",
    )
    assert wrong_line.status_code == 422
    assert wrong_line.json()["error"]["code"] == "INVALID_TRIP_DATA"
    assert ScheduledTrip.objects.count() == 0

    # Create valid trip, check duplicate identifier rejection, then deactivate stop and verify publish fails.
    valid_payload = {
        "patternId": str(pattern.id),
        "publicIdentifier": "T-VALID",
        "startTime": "10:00:00",
        "stopTimes": [
            {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 0},
            {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 10, "departureOffsetMinutes": 10},
            {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 20, "departureOffsetMinutes": 20},
        ],
    }
    assert staff.post(trips_url, valid_payload, format="json").status_code == 201
    dup_resp = staff.post(trips_url, valid_payload, format="json")
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "TRIP_ALREADY_EXISTS"

    deactivate_stop(stops[1])
    pub_blocked = staff.post(_staff_schedule_publish_url(schedule_id), {}, format="json")
    assert pub_blocked.status_code == 422
    assert pub_blocked.json()["error"]["code"] == "INACTIVE_NETWORK_REFERENCE"


@pytest.mark.django_db
@pytest.mark.req("FR-073")
def test_trip_and_stop_time_models_enforce_database_constraints() -> None:
    _, pattern, _, ps_ids, _, variant_id = _create_draft_schedule_with_pattern()
    trip = ScheduledTrip.objects.create(
        variant_id=variant_id,
        pattern=pattern,
        public_identifier="DB-1",
        start_time=time(7, 0),
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        ScheduledTrip.objects.create(
            variant_id=variant_id,
            pattern=pattern,
            public_identifier="",
            start_time=time(8, 0),
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        StopTime.objects.create(
            scheduled_trip=trip,
            pattern_stop_id=ps_ids[0],
            arrival_offset_minutes=10,
            departure_offset_minutes=5,
        )


@pytest.mark.unit
@pytest.mark.req("FR-073")
def test_openapi_schema_includes_trip_schedule_and_departure_endpoints() -> None:
    output = StringIO()
    call_command("spectacular", format="openapi-json", validate=True, fail_on_warn=True, stdout=output)
    schema = json.loads(output.getvalue())

    trips_path = "/api/core/v1/staff/schedules/{schedule_id}/variants/{variant_id}/trips"
    assert "200" in schema["paths"][trips_path]["get"]["responses"]
    assert "201" in schema["paths"][trips_path]["post"]["responses"]
    assert "200" in schema["paths"]["/api/core/v1/lines/{line_id}/schedule"]["get"]["responses"]
    assert "200" in schema["paths"]["/api/core/v1/stops/{stop_id}/departures"]["get"]["responses"]


@pytest.mark.django_db
@pytest.mark.req("FR-074")
def test_trip_edit_and_inactive_stop_rejections_preserve_persisted_state() -> None:
    """Verify invalid trip updates and inactive stop references fail atomically without partial writes."""
    _, pattern, stops, ps_ids, schedule_id, variant_id = _create_draft_schedule_with_pattern()
    staff = _signed_in_client(email="staff-trips-rollback@example.com", role=RoleAssignment.Role.STAFF)
    trips_url = _staff_trips_url(schedule_id, variant_id)

    valid_payload = {
        "patternId": str(pattern.id),
        "publicIdentifier": "T-ORIG",
        "startTime": "08:00:00",
        "stopTimes": [
            {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 0},
            {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 10, "departureOffsetMinutes": 11},
            {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 20, "departureOffsetMinutes": 20},
        ],
    }
    create_resp = staff.post(trips_url, valid_payload, format="json")
    assert create_resp.status_code == 201
    trip = ScheduledTrip.objects.get(id=uuid.UUID(create_resp.json()["id"]))
    initial_version = trip.version

    # PATCH with unordered stop times is rejected and leaves persisted trip & stop times intact.
    bad_patch = staff.patch(
        _staff_trip_detail_url(schedule_id, variant_id, trip.id),
        {
            "startTime": "08:30:00",
            "stopTimes": [
                {"patternStopId": str(ps_ids[0]), "arrivalOffsetMinutes": 0, "departureOffsetMinutes": 5},
                {"patternStopId": str(ps_ids[1]), "arrivalOffsetMinutes": 15, "departureOffsetMinutes": 15},
                {"patternStopId": str(ps_ids[2]), "arrivalOffsetMinutes": 12, "departureOffsetMinutes": 12},
            ],
        },
        format="json",
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["error"]["code"] == "INVALID_STOP_TIME_ORDER"
    trip.refresh_from_db()
    assert trip.version == initial_version
    assert trip.start_time == time(8, 0)
    persisted_offsets = list(
        StopTime.objects.filter(scheduled_trip=trip)
        .order_by("pattern_stop__position")
        .values_list("arrival_offset_minutes", "departure_offset_minutes")
    )
    assert persisted_offsets == [(0, 0), (10, 11), (20, 20)]

    # Deactivate a stop referenced by the pattern; creating, editing, and publishing must all reject cleanly.
    deactivate_stop(stops[1])

    inactive_create = staff.post(
        trips_url,
        {
            "patternId": str(pattern.id),
            "publicIdentifier": "T-INACTIVE",
            "startTime": "09:00:00",
            "stopTimes": valid_payload["stopTimes"],
        },
        format="json",
    )
    assert inactive_create.status_code == 422
    assert inactive_create.json()["error"]["code"] == "INACTIVE_NETWORK_REFERENCE"
    assert ScheduledTrip.objects.filter(variant_id=variant_id).count() == 1

    inactive_patch = staff.patch(
        _staff_trip_detail_url(schedule_id, variant_id, trip.id),
        {"startTime": "08:15:00"},
        format="json",
    )
    assert inactive_patch.status_code == 422
    assert inactive_patch.json()["error"]["code"] == "INACTIVE_NETWORK_REFERENCE"
    trip.refresh_from_db()
    assert trip.version == initial_version
    assert trip.start_time == time(8, 0)

    pub_blocked = staff.post(_staff_schedule_publish_url(schedule_id), {}, format="json")
    assert pub_blocked.status_code == 422
    assert pub_blocked.json()["error"]["code"] == "INACTIVE_NETWORK_REFERENCE"
    schedule = Schedule.objects.get(id=schedule_id)
    assert schedule.status == Schedule.Status.DRAFT
    assert schedule.published_at is None
