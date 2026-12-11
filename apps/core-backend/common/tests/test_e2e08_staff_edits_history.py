"""E2E-08 staff edits against passenger-used network data, with operational history (MET-185).

One staff journey through the real core-backend staff API: build a line and a published timetable that passengers
read, reject inconsistent edits, edit entities the published trip still uses, supersede the timetable, then run a
disruption from registration to closure. Passenger views, outbox events, disruption history, the staff audit and the
retained historical records are checked along the way. Ticket terms are covered in ticketing-service
(``tickets/tests/test_e2e08_ticket_type_edits.py``) and notification delivery in E2E-05.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from metro_common.events import DisruptionEventV1
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from audit.models import AuditRecord
from network.models import PatternStop, RoutePattern
from outbox.models import OutboxEvent
from schedules.models import ScheduledTrip

pytestmark = [pytest.mark.django_db]

API = "/api/core/v1"
STAFF = f"{API}/staff"


def _sign_in(role: str, full_name: str) -> tuple[APIClient, str]:
    """Create a throw-away user with ``role`` and return an authenticated client and the user id."""
    email = f"e2e08-{role.lower()}-{uuid.uuid4().hex[:8]}@example.com"
    password = "test-pass-e2e-08"
    user = create_user_credentials(email=email, raw_password=password, full_name=full_name, role=role)
    login = APIClient().post(f"{API}/auth/login", {"email": email, "password": password}, format="json")
    assert login.status_code == 200
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.json()['accessToken']}")
    return client, str(user.id)


def _ok(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, (response.status_code, response.content[:400])
    return response.json()


def _rejected(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, (response.status_code, response.content[:400])
    assert response.json()["error"]["code"] == code


def _service_day() -> tuple[date, datetime]:
    """Today in the operating timezone and its local midnight in UTC, so a disruption applies to today's trips."""
    local = ZoneInfo(settings.OPERATING_TIMEZONE)
    today = datetime.now(UTC).astimezone(local).date()
    return today, datetime.combine(today, time(0, 0), tzinfo=local).astimezone(UTC)


def _stop_times(pattern_id: str, offsets: list[tuple[int, int]]) -> list[dict[str, Any]]:
    ps_ids = PatternStop.objects.filter(pattern_id=pattern_id).order_by("position").values_list("id", flat=True)
    return [
        {"patternStopId": str(ps), "arrivalOffsetMinutes": arr, "departureOffsetMinutes": dep}
        for ps, (arr, dep) in zip(ps_ids, offsets, strict=True)
    ]


def _build_network(staff: APIClient) -> dict[str, Any]:
    """E8-01: stops, a line and its ordered pattern, all through the staff API."""
    stops = [
        _ok(staff.post(f"{STAFF}/stops", {"code": f"E8-{n}", "name": f"E2E08 {n}"}, format="json"), 201)
        for n in ("A", "B", "C", "X")
    ]
    _ok(staff.post(f"{STAFF}/stops/{stops[3]['id']}/deactivate"))
    line = _ok(staff.post(f"{STAFF}/lines", {"code": "E8-L", "name": "E2E08 line"}, format="json"), 201)
    pattern_url = f"{STAFF}/lines/{line['id']}/patterns"

    # E8-02: unknown and inactive stop references are rejected without a pattern or an audit record.
    audits = AuditRecord.objects.count()
    unknown = {"directionLabel": "Outbound", "stopIds": [stops[0]["id"], str(uuid.uuid4())]}
    _rejected(staff.put(pattern_url, unknown, format="json"), 400, "INVALID_STOP_REFERENCE")
    inactive = {"directionLabel": "Outbound", "stopIds": [stops[0]["id"], stops[3]["id"]]}
    _rejected(staff.put(pattern_url, inactive, format="json"), 400, "INVALID_STOP_REFERENCE")
    assert not RoutePattern.objects.filter(line_id=line["id"]).exists()
    assert AuditRecord.objects.count() == audits

    body = {"directionLabel": "Outbound", "stopIds": [s["id"] for s in stops[:3]]}
    pattern = _ok(staff.put(pattern_url, body, format="json"))["patterns"][0]
    return {"stops": stops[:3], "line": line, "pattern_id": pattern["id"]}


def _publish_timetable(staff: APIClient, net: dict[str, Any], today: date) -> dict[str, Any]:
    """E8-01/E8-02: a schedule, its variant and a trip; inconsistent stop times are rejected first."""
    schedule = _ok(
        staff.post(
            f"{STAFF}/schedules",
            {
                "lineId": net["line"]["id"], "name": "E2E08 timetable",
                "validFrom": (today - timedelta(days=1)).isoformat(),
                "validTo": (today + timedelta(days=30)).isoformat(),
                "variants": [{"code": "DAILY", "name": "Daily", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5, 6, 7]}],
            },
            format="json",
        ),
        201,
    )  # fmt: skip
    variant_id = schedule["variants"][0]["id"]
    trips_url = f"{STAFF}/schedules/{schedule['id']}/variants/{variant_id}/trips"
    trip_body = {"patternId": net["pattern_id"], "publicIdentifier": "E8-1200", "startTime": "12:00:00"}

    audits = AuditRecord.objects.count()
    backwards = _stop_times(net["pattern_id"], [(0, 1), (15, 16), (12, 12)])
    _rejected(
        staff.post(trips_url, {**trip_body, "stopTimes": backwards}, format="json"), 422, "INVALID_STOP_TIME_ORDER"
    )
    assert not ScheduledTrip.objects.filter(variant_id=variant_id).exists()
    assert AuditRecord.objects.count() == audits

    stop_times = _stop_times(net["pattern_id"], [(0, 1), (10, 11), (20, 21)])
    trip = _ok(staff.post(trips_url, {**trip_body, "stopTimes": stop_times}, format="json"), 201)
    _ok(staff.post(f"{STAFF}/schedules/{schedule['id']}/publish"))
    return {"schedule_id": schedule["id"], "variant_id": variant_id, "trip_id": trip["id"]}


def _public_trip(visitor: APIClient, line_id: str, today: date) -> dict[str, Any]:
    body = _ok(visitor.get(f"{API}/lines/{line_id}/schedule", {"serviceDate": today.isoformat()}))
    (trip,) = body["trips"]
    return trip


def _assert_passenger_sees_timetable(visitor: APIClient, net: dict[str, Any], tt: dict[str, Any], today: date) -> None:
    """E8-01: public consultation serves the staff-built line, its ordered stops, timetable and departures."""
    line_id = net["line"]["id"]
    assert line_id in [item["id"] for item in _ok(visitor.get(f"{API}/lines"))["results"]]
    ordered = _ok(visitor.get(f"{API}/lines/{line_id}/stops"))
    (pattern,) = ordered["patterns"]
    assert [s["stopId"] for s in pattern["stops"]] == [s["id"] for s in net["stops"]]
    trip = _public_trip(visitor, line_id, today)
    assert trip["id"] == tt["trip_id"] and trip["operationalStatus"] == "ON_TIME"
    departures = _ok(visitor.get(f"{API}/stops/{net['stops'][1]['id']}/departures", {"serviceDate": today.isoformat()}))
    assert [d["tripId"] for d in departures["departures"]] == [tt["trip_id"]]


def _edit_used_references(staff: APIClient, visitor: APIClient, net: dict, tt: dict, today: date) -> dict[str, Any]:
    """E8-03: edits to entities the published trip uses keep it readable; a superseding revision replaces it."""
    stops, line_id = net["stops"], net["line"]["id"]
    _ok(staff.post(f"{STAFF}/stops/{stops[2]['id']}/deactivate"))
    new_pattern = {"directionLabel": "Outbound", "stopIds": [stops[0]["id"], stops[1]["id"]]}
    pattern_v2 = _ok(staff.put(f"{STAFF}/lines/{line_id}/patterns", new_pattern, format="json"))["patterns"][0]

    still_served = _public_trip(visitor, line_id, today)
    assert still_served["id"] == tt["trip_id"]
    assert [st["stopId"] for st in still_served["stopTimes"]] == [s["id"] for s in stops]

    trip_url = f"{STAFF}/schedules/{tt['schedule_id']}/variants/{tt['variant_id']}/trips/{tt['trip_id']}"
    _rejected(staff.patch(trip_url, {"startTime": "13:00:00"}, format="json"), 409, "SCHEDULE_NOT_EDITABLE")

    draft = _ok(staff.post(f"{STAFF}/schedules/{tt['schedule_id']}/revise"), 201)
    draft_variant = draft["variants"][0]["id"]
    draft_trips = f"{STAFF}/schedules/{draft['id']}/variants/{draft_variant}/trips"
    (draft_trip,) = _ok(staff.get(draft_trips))["results"]
    publish_url = f"{STAFF}/schedules/{draft['id']}/publish"
    supersede = {"supersedeExisting": True}
    _rejected(staff.post(publish_url, supersede, format="json"), 422, "INACTIVE_NETWORK_REFERENCE")

    moved = {"patternId": pattern_v2["id"], "stopTimes": _stop_times(pattern_v2["id"], [(0, 1), (15, 16)])}
    _ok(staff.patch(f"{draft_trips}/{draft_trip['id']}", moved, format="json"))
    _ok(staff.post(publish_url, supersede, format="json"))
    assert _public_trip(visitor, line_id, today)["id"] == draft_trip["id"]
    return {"schedule_id": draft["id"], "trip_id": draft_trip["id"]}


def _run_disruption(staff_a: APIClient, staff_b: APIClient, visitor: APIClient, line_id: str, day_start: datetime,
                    today: date) -> str:  # fmt: skip
    """E8-06: register, edit, extend and close a disruption; passenger views follow every step."""
    created = staff_a.post(
        f"{STAFF}/disruptions",
        {
            "type": "DELAY", "title": "E2E08 signal fault", "description": "Signal check", "delayMinutes": 10,
            "effectiveFrom": day_start.isoformat(), "effectiveTo": (day_start + timedelta(hours=26)).isoformat(),
            "scope": {"lineIds": [line_id], "stopIds": [], "tripIds": []},
        },
        format="json", HTTP_X_CORRELATION_ID="e2e08-register",
    )  # fmt: skip
    disruption_id = _ok(created, 201)["id"]
    assert [d["id"] for d in _ok(visitor.get(f"{API}/disruptions"))["results"]] == [disruption_id]
    delayed = _public_trip(visitor, line_id, today)
    assert (delayed["operationalStatus"], delayed["delayMinutes"]) == ("DELAYED", 10)

    url = f"{STAFF}/disruptions/{disruption_id}"
    edit = {"title": "E2E08 severe signal fault", "delayMinutes": 25}
    _ok(staff_b.patch(url, edit, format="json", HTTP_X_CORRELATION_ID="e2e08-edit"))
    extend = {"effectiveTo": (day_start + timedelta(hours=29)).isoformat()}
    _ok(staff_a.post(f"{url}/extend", extend, format="json", HTTP_X_CORRELATION_ID="e2e08-extend"))
    assert _public_trip(visitor, line_id, today)["delayMinutes"] == 25
    assert _ok(visitor.get(f"{API}/disruptions/{disruption_id}"))["title"] == "E2E08 severe signal fault"

    _ok(staff_b.post(f"{url}/close", {}, format="json", HTTP_X_CORRELATION_ID="e2e08-close"))
    assert _ok(visitor.get(f"{API}/disruptions"))["results"] == []
    assert _ok(visitor.get(f"{API}/disruptions/{disruption_id}"))["status"] == "CLOSED"
    restored = _public_trip(visitor, line_id, today)
    assert (restored["operationalStatus"], restored["delayMinutes"]) == ("ON_TIME", None)
    return disruption_id


def _assert_disruption_events(disruption_id: str, line_id: str) -> None:
    """E8-07: each staff step leaves one outbox event that notification-service consumes (E2E-05)."""
    rows = OutboxEvent.objects.filter(event_type__startswith="Disruption").order_by("created_at", "id")
    events = [(row.event_type, DisruptionEventV1.model_validate(row.body["payload"])) for row in rows]
    assert [kind for kind, _ in events] == [
        "DisruptionCreated", "DisruptionUpdated", "DisruptionUpdated", "DisruptionClosed",
    ]  # fmt: skip
    assert [event.version for _, event in events] == [1, 2, 3, 4]
    for _, event in events:
        assert str(event.disruption_id) == disruption_id
        assert line_id in event.line_ids
    assert events[-1][1].status == "CLOSED"


def _assert_disruption_history(staff: APIClient, disruption_id: str, staff_a_id: str, staff_b_id: str) -> None:
    """E8-09: the disruption history names the actor and UTC time of every change, in order."""
    items = _ok(staff.get(f"{STAFF}/disruptions/{disruption_id}/history"))["results"]
    assert [i["action"] for i in items] == ["REGISTERED", "UPDATED", "UPDATED", "CLOSED"]
    assert [i["actorId"] for i in items] == [staff_a_id, staff_b_id, staff_a_id, staff_b_id]
    assert [i["correlationId"] for i in items] == ["e2e08-register", "e2e08-edit", "e2e08-extend", "e2e08-close"]
    times = [datetime.fromisoformat(i["occurredAt"]) for i in items]
    assert times == sorted(times) and all(t.utcoffset() == timedelta(0) for t in times)


def _assert_staff_audit(staff: APIClient, net: dict[str, Any], tt: dict[str, Any], staff_a_id: str) -> None:
    """E8-09: the staff audit records the network and schedule edits with the acting staff member."""
    line_rows = _ok(staff.get(f"{STAFF}/audit", {"entityType": "line", "entityId": net["line"]["id"]}))["results"]
    assert sorted(r["action"] for r in line_rows) == ["line.created", "line.pattern_set", "line.pattern_set"]
    schedule_rows = _ok(staff.get(f"{STAFF}/audit", {"entityType": "schedule", "entityId": tt["schedule_id"]}))
    assert {"schedule.created", "schedule.published"} <= {r["action"] for r in schedule_rows["results"]}
    stop_rows = _ok(staff.get(f"{STAFF}/audit", {"entityType": "stop", "entityId": net["stops"][2]["id"]}))
    assert sorted(r["action"] for r in stop_rows["results"]) == ["stop.created", "stop.deactivated"]
    for row in line_rows + schedule_rows["results"] + stop_rows["results"]:
        assert (row["actorId"], row["actorRole"]) == (staff_a_id, "staff")


def _assert_history_retained(staff: APIClient, tt: dict[str, Any], disruption_id: str) -> None:
    """E8-10: superseded timetable, its trip and stop times, and the closed disruption stay readable (A-09)."""
    old = _ok(staff.get(f"{STAFF}/schedules/{tt['schedule_id']}"))
    assert old["status"] == "RETIRED" and old["retiredAt"] is not None
    (old_trip,) = _ok(staff.get(f"{STAFF}/schedules/{tt['schedule_id']}/variants/{tt['variant_id']}/trips"))["results"]
    assert old_trip["id"] == tt["trip_id"]
    assert [st["arrivalOffsetMinutes"] for st in old_trip["stopTimes"]] == [0, 10, 20]
    closed = _ok(staff.get(f"{STAFF}/disruptions/{disruption_id}"))
    assert closed["status"] == "CLOSED" and closed["closedAt"] is not None


@pytest.mark.req("E2E-08", "FR-070", "FR-071", "FR-072", "FR-073", "FR-074", "FR-075")
@pytest.mark.req("FR-010", "FR-064", "FR-069", "FR-092", "FR-093", "FR-095", "FR-103", "NFR-057")
def test_e2e_08_staff_edits_keep_passenger_data_and_record_history() -> None:
    """Staff journey over passenger-used data: consistency, preserved references, disruption lifecycle, history."""
    staff_a, staff_a_id = _sign_in(RoleAssignment.Role.STAFF, "E2E08 Staff A")
    staff_b, staff_b_id = _sign_in(RoleAssignment.Role.STAFF, "E2E08 Staff B")
    visitor = APIClient()
    today, day_start = _service_day()

    net = _build_network(staff_a)
    original = _publish_timetable(staff_a, net, today)
    _assert_passenger_sees_timetable(visitor, net, original, today)
    _edit_used_references(staff_a, visitor, net, original, today)

    disruption_id = _run_disruption(staff_a, staff_b, visitor, net["line"]["id"], day_start, today)
    _assert_disruption_events(disruption_id, net["line"]["id"])
    _assert_disruption_history(staff_a, disruption_id, staff_a_id, staff_b_id)
    _assert_staff_audit(staff_a, net, original, staff_a_id)
    _assert_history_retained(staff_b, original, disruption_id)
