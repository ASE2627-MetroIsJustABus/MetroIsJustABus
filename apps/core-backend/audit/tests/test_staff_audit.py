"""NFR-057: every core staff write leaves one append-only audit record (MET-120).

Network (lines, stops, line patterns) and schedules (holidays, schedules, variants, scheduled trips). Disruptions keep
their own append-only history (DisruptionChange, FR-095) and are linked, not recorded twice.
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import RoleAssignment, User
from accounts.services import create_user_credentials
from audit import services as audit_services
from audit.models import AuditRecord
from disruptions.models import DisruptionChange
from network.models import Line, PatternStop, RoutePattern, Stop

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-057")]

API = "/api/core/v1"
AUDIT_URL = f"{API}/staff/audit"


def _client(email: str, role: str) -> APIClient:
    password = "pass-audit-nfr057"
    create_user_credentials(email=email, raw_password=password, full_name="Audit Tester", role=role)
    client = APIClient()
    token = client.post(f"{API}/auth/login", {"email": email, "password": password}, format="json").json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token['accessToken']}")
    return client


@pytest.fixture
def staff() -> APIClient:
    return _client("staff-audit@example.com", RoleAssignment.Role.STAFF)


@pytest.fixture
def staff_id(staff: APIClient) -> uuid.UUID:
    return User.objects.get(email="staff-audit@example.com").id


class Journey:
    """Run one staff request and check it added exactly one matching audit record."""

    def __init__(self, client: APIClient, actor_id: uuid.UUID) -> None:
        self.client = client
        self.actor_id = actor_id
        self.actions: list[str] = []

    def step(
        self, method: str, path: str, action: str, entity_type: str, body: dict[str, Any] | None = None,
        entity_id: str | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        before = AuditRecord.objects.count()
        response = getattr(self.client, method)(
            f"{API}{path}", body or {}, format="json", HTTP_X_CORRELATION_ID=f"nfr057-{action}"
        )
        assert response.status_code in (200, 201), (action, response.status_code, response.content[:300])
        payload = response.json()
        assert AuditRecord.objects.count() == before + 1, action
        record = AuditRecord.objects.order_by("-occurred_at", "-id").first()
        assert record is not None
        assert (record.action, record.entity_type) == (action, entity_type)
        assert str(record.entity_id) == (entity_id or payload["id"])
        assert (record.actor_id, record.actor_role) == (self.actor_id, "staff")
        assert record.correlation_id == f"nfr057-{action}"
        self.actions.append(action)
        return payload


def test_every_network_and_schedule_write_path_leaves_one_record(staff: APIClient, staff_id: uuid.UUID) -> None:
    j = Journey(staff, staff_id)
    stops = [
        j.step("post", "/staff/stops", "stop.created", "stop", {"code": f"AU-{n}", "name": f"Audit {n}"})
        for n in ("A", "B", "C", "D")
    ]
    j.step("patch", f"/staff/stops/{stops[0]['id']}", "stop.updated", "stop", {"name": "Audit A2"}, stops[0]["id"])
    j.step("post", f"/staff/stops/{stops[3]['id']}/deactivate", "stop.deactivated", "stop", entity_id=stops[3]["id"])

    line = j.step("post", "/staff/lines", "line.created", "line", {"code": "AU-L1", "name": "Audit line"})
    j.step("patch", f"/staff/lines/{line['id']}", "line.updated", "line", {"name": "Audit line 1"}, line["id"])
    j.step(
        "put", f"/staff/lines/{line['id']}/patterns", "line.pattern_set", "line",
        {"directionLabel": "Outbound", "stopIds": [s["id"] for s in stops[:3]]}, line["id"],
    )  # fmt: skip
    spare = j.step("post", "/staff/lines", "line.created", "line", {"code": "AU-L2", "name": "Spare line"})
    j.step("post", f"/staff/lines/{spare['id']}/deactivate", "line.deactivated", "line", entity_id=spare["id"])

    holiday = j.step(
        "post", "/staff/holidays", "holiday.created", "holiday", {"serviceDate": "2026-12-25", "name": "Xmas"}
    )
    j.step(
        "patch", f"/staff/holidays/{holiday['id']}", "holiday.updated", "holiday", {"name": "Xmas Day"}, holiday["id"]
    )
    j.step(
        "post", f"/staff/holidays/{holiday['id']}/deactivate", "holiday.deactivated", "holiday", entity_id=holiday["id"]
    )

    schedule = j.step(
        "post", "/staff/schedules", "schedule.created", "schedule",
        {"lineId": line["id"], "name": "Audit timetable", "validFrom": "2026-12-01", "validTo": "2027-03-31",
         "variants": [{"code": "WEEKDAYS", "name": "Weekdays", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5]}]},
    )  # fmt: skip
    sid = schedule["id"]
    j.step("patch", f"/staff/schedules/{sid}", "schedule.updated", "schedule", {"name": "Audit timetable 2"}, sid)
    variant = j.step(
        "post", f"/staff/schedules/{sid}/variants", "schedule_variant.created", "schedule_variant",
        {"code": "SAT", "name": "Saturday", "conditionType": "WEEKLY", "weekdays": [6]},
    )  # fmt: skip
    vpath = f"/staff/schedules/{sid}/variants/{variant['id']}"
    j.step("patch", vpath, "schedule_variant.updated", "schedule_variant", {"name": "Saturdays"}, variant["id"])
    j.step("post", f"{vpath}/deactivate", "schedule_variant.deactivated", "schedule_variant", entity_id=variant["id"])

    weekdays = next(v for v in schedule["variants"] if v["code"] == "WEEKDAYS")
    pattern = RoutePattern.objects.get(line_id=line["id"])
    ps_ids = list(PatternStop.objects.filter(pattern=pattern).order_by("position").values_list("id", flat=True))
    tpath = f"/staff/schedules/{sid}/variants/{weekdays['id']}/trips"
    trip = j.step(
        "post", tpath, "scheduled_trip.created", "scheduled_trip",
        {"patternId": str(pattern.id), "publicIdentifier": "AU-0800", "startTime": "08:00:00",
         "stopTimes": [{"patternStopId": str(p), "arrivalOffsetMinutes": i * 10, "departureOffsetMinutes": i * 10}
                       for i, p in enumerate(ps_ids)]},
    )  # fmt: skip
    j.step(
        "patch", f"{tpath}/{trip['id']}", "scheduled_trip.updated", "scheduled_trip",
        {"publicIdentifier": "AU-0805"}, trip["id"],
    )  # fmt: skip
    j.step(
        "post", f"{tpath}/{trip['id']}/deactivate", "scheduled_trip.deactivated", "scheduled_trip", entity_id=trip["id"]
    )

    j.step("post", f"/staff/schedules/{sid}/publish", "schedule.published", "schedule", entity_id=sid)
    j.step("post", f"/staff/schedules/{sid}/revise", "schedule.revised", "schedule")
    j.step("post", f"/staff/schedules/{sid}/retire", "schedule.retired", "schedule", entity_id=sid)

    assert sorted(set(j.actions)) == sorted(
        {
            "stop.created", "stop.updated", "stop.deactivated",
            "line.created", "line.updated", "line.pattern_set", "line.deactivated",
            "holiday.created", "holiday.updated", "holiday.deactivated",
            "schedule.created", "schedule.updated", "schedule.published", "schedule.revised", "schedule.retired",
            "schedule_variant.created", "schedule_variant.updated", "schedule_variant.deactivated",
            "scheduled_trip.created", "scheduled_trip.updated", "scheduled_trip.deactivated",
        }
    )  # fmt: skip
    pattern_change = AuditRecord.objects.get(action="line.pattern_set")
    assert pattern_change.changes == {"Outbound": {"before": None, "after": [s["id"] for s in stops[:3]]}}
    renamed = AuditRecord.objects.get(action="stop.updated")
    # Only the changed fields: the name and the row version the service bumps.
    assert renamed.changes == {"name": {"before": "Audit A", "after": "Audit A2"}, "version": {"before": 1, "after": 2}}
    published = AuditRecord.objects.get(action="schedule.published")
    assert published.changes["status"] == {"before": "DRAFT", "after": "PUBLISHED"}


def test_rejected_edits_record_nothing(staff: APIClient) -> None:
    line = Line.objects.create(code="AU-R", name="Rejected")
    before = AuditRecord.objects.count()
    assert staff.patch(f"{API}/staff/lines/{uuid.uuid4()}", {"name": "x"}, format="json").status_code == 404
    assert staff.post(f"{API}/staff/stops", {"code": ""}, format="json").status_code == 400
    assert staff.put(
        f"{API}/staff/lines/{line.id}/patterns", {"directionLabel": "Outbound", "stopIds": [str(uuid.uuid4())]},
        format="json",
    ).status_code in (400, 404, 409, 422)  # fmt: skip
    assert AuditRecord.objects.count() == before


def test_a_failed_audit_write_rolls_the_change_back(staff: APIClient, monkeypatch: pytest.MonkeyPatch) -> None:
    stop = Stop.objects.create(code="AU-RB", name="Before")

    def broken(**_kwargs: object) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(audit_services, "_insert_record", broken)
    response = staff.patch(f"{API}/staff/stops/{stop.id}", {"name": "After"}, format="json")

    assert response.status_code == 500
    stop.refresh_from_db()
    assert stop.name == "Before"
    assert not AuditRecord.objects.exists()


def test_records_are_append_only(staff: APIClient) -> None:
    staff.post(f"{API}/staff/stops", {"code": "AU-AO", "name": "Append only"}, format="json")
    record = AuditRecord.objects.get()
    record.action = "tampered"
    with pytest.raises(ValueError):
        record.save()
    with pytest.raises(ValueError):
        record.delete()
    with pytest.raises(ValueError):
        AuditRecord.objects.update(action="tampered")
    with pytest.raises(ValueError):
        AuditRecord.objects.all().delete()
    assert AuditRecord.objects.get().action == "stop.created"


def test_disruptions_use_their_own_history_and_are_not_recorded_twice(staff: APIClient) -> None:
    line = Line.objects.create(code="AU-DS", name="Disrupted")
    response = staff.post(
        f"{API}/staff/disruptions",
        {"type": "DELAY", "title": "Audit delay", "delayMinutes": 5, "scope": {"lineIds": [str(line.id)]}},
        format="json",
    )
    assert response.status_code == 201
    assert DisruptionChange.objects.filter(disruption_id=response.json()["id"]).count() == 1
    assert not AuditRecord.objects.exists()


def test_read_api_filters_paginates_and_is_staff_only(staff: APIClient, staff_id: uuid.UUID) -> None:
    other = _client("other-staff@example.com", RoleAssignment.Role.STAFF)
    first = staff.post(f"{API}/staff/stops", {"code": "AU-F1", "name": "One"}, format="json").json()
    staff.post(f"{API}/staff/lines", {"code": "AU-F2", "name": "Two"}, format="json")
    other.patch(f"{API}/staff/stops/{first['id']}", {"name": "One bis"}, format="json")

    results = staff.get(AUDIT_URL).json()["results"]
    assert [r["action"] for r in results] == ["stop.updated", "line.created", "stop.created"]
    stop_rows = staff.get(AUDIT_URL, {"entityType": "stop", "entityId": first["id"]}).json()["results"]
    assert [r["action"] for r in stop_rows] == ["stop.updated", "stop.created"]
    mine = staff.get(AUDIT_URL, {"actorId": str(staff_id)}).json()["results"]
    assert {r["actorId"] for r in mine} == {str(staff_id)} and len(mine) == 2
    now = timezone.now()
    assert staff.get(AUDIT_URL, {"to": (now - timedelta(days=1)).isoformat()}).json()["results"] == []
    assert len(staff.get(AUDIT_URL, {"from": (now - timedelta(days=1)).isoformat()}).json()["results"]) == 3
    page = staff.get(AUDIT_URL, {"limit": 2}).json()
    assert len(page["results"]) == 2 and page["next"]
    assert len(staff.get(page["next"]).json()["results"]) == 1
    assert staff.get(AUDIT_URL, {"actorId": "nope"}).status_code == 400

    visitor = APIClient().get(AUDIT_URL)
    assert visitor.status_code == 401 and visitor.json()["error"]["code"] == "NOT_AUTHENTICATED"
    passenger = _client("pax-audit@example.com", RoleAssignment.Role.PASSENGER).get(AUDIT_URL)
    assert passenger.status_code == 403 and passenger.json()["error"]["code"] == "PERMISSION_DENIED"


def test_records_and_responses_hold_no_personal_data(staff: APIClient) -> None:
    staff.post(f"{API}/staff/stops", {"code": "AU-PD", "name": "Private?"}, format="json")
    stored = json.dumps(list(AuditRecord.objects.values("changes", "actor_role", "action", "correlation_id")))
    served = staff.get(AUDIT_URL).content.decode()
    for text in (stored, served):
        assert "@" not in text
        assert "staff-audit" not in text
        for key in ("email", "fullName", "phone", "password", "token"):
            assert f'"{key}' not in text


def test_read_api_query_count_does_not_grow_with_records(staff: APIClient) -> None:
    def queries() -> int:
        with CaptureQueriesContext(connection) as captured:
            assert staff.get(AUDIT_URL).status_code == 200
        return len(captured.captured_queries)

    staff.post(f"{API}/staff/stops", {"code": "AU-Q0", "name": "Q"}, format="json")
    few = queries()
    for i in range(10):
        staff.post(f"{API}/staff/stops", {"code": f"AU-Q{i + 1}", "name": "Q"}, format="json")
    assert queries() == few
    assert few <= 6  # authentication (session and role checks) plus one page query
