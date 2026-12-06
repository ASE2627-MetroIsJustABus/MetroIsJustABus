import json
import uuid
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from network.models import Line, PatternStop, RoutePattern, Stop

LOGIN_URL = "/api/core/v1/auth/login"
STAFF_DISRUPTIONS_URL = "/api/core/v1/staff/disruptions"
PASSENGER_DISRUPTIONS_URL = "/api/core/v1/disruptions"
LINES_URL = "/api/core/v1/lines"
STOPS_URL = "/api/core/v1/stops"


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current

    def set(self, current: datetime) -> None:
        self._current = current


def _login_staff() -> APIClient:
    email = f"staff-{uuid.uuid4().hex[:8]}@example.com"
    credential = f"test-{uuid.uuid4().hex}"
    create_user_credentials(
        email=email,
        raw_password=credential,
        full_name="Operations Staff",
        role=RoleAssignment.Role.STAFF,
    )
    client = APIClient()
    response = client.post(LOGIN_URL, {"email": email, "password": credential}, format="json")
    assert response.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return authed


def _by_code(items: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    return {str(item["code"]): item for item in items}


@pytest.mark.django_db
@pytest.mark.req("FR-003")
@pytest.mark.req("FR-010")
def test_passenger_network_views_compare_before_and_after_registering_disruptions() -> None:
    staff = _login_staff()
    visitor = APIClient()

    l1 = Line.objects.create(code="L10-A", name="Line Ten A")
    l2 = Line.objects.create(code="L10-B", name="Line Ten B")
    s1 = Stop.objects.create(code="S10-1", name="Stop One")
    s2 = Stop.objects.create(code="S10-2", name="Shared Stop Two")
    s3 = Stop.objects.create(code="S10-3", name="Stop Three")

    p1 = RoutePattern.objects.create(line=l1, direction_label="Outbound", revision=1, status="PUBLISHED")
    PatternStop.objects.create(pattern=p1, stop=s1, position=1)
    PatternStop.objects.create(pattern=p1, stop=s2, position=2)
    p2 = RoutePattern.objects.create(line=l2, direction_label="Outbound", revision=1, status="PUBLISHED")
    PatternStop.objects.create(pattern=p2, stop=s2, position=1)
    PatternStop.objects.create(pattern=p2, stop=s3, position=2)

    # Before registering any disruption: all lines, stops, and line-stop sequences are unaffected.
    lines_before = _by_code(visitor.get(LINES_URL).json()["results"])
    stops_before = _by_code(visitor.get(STOPS_URL).json()["results"])
    l1_detail_before = visitor.get(f"{LINES_URL}/{l1.id}/stops").json()
    s2_lines_before = visitor.get(f"{STOPS_URL}/{s2.id}/lines").json()
    assert lines_before["L10-A"]["disruptions"] == []
    assert lines_before["L10-B"]["disruptions"] == []
    assert stops_before["S10-1"]["disruptions"] == []
    assert stops_before["S10-2"]["disruptions"] == []
    assert stops_before["S10-3"]["disruptions"] == []
    assert l1_detail_before["disruptions"] == []
    assert [stop["disruptions"] for stop in l1_detail_before["patterns"][0]["stops"]] == [[], []]
    assert s2_lines_before["disruptions"] == []
    assert [line["disruptions"] for line in s2_lines_before["lines"]] == [[], []]
    assert visitor.get(PASSENGER_DISRUPTIONS_URL).json()["results"] == []

    now = datetime.now(UTC)
    line_disruption = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Signal delay on L10-A",
            "delayMinutes": 12,
            "effectiveFrom": (now - timedelta(minutes=5)).isoformat(),
            "effectiveTo": (now + timedelta(minutes=45)).isoformat(),
            "scope": {"lineIds": [str(l1.id)]},
        },
        format="json",
    )
    assert line_disruption.status_code == 201
    line_disruption_id = line_disruption.json()["id"]

    stop_disruption = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DIVERSION",
            "title": "Platform works at S10-1",
            "effectiveFrom": (now - timedelta(minutes=2)).isoformat(),
            "effectiveTo": (now + timedelta(minutes=45)).isoformat(),
            "scope": {"stopIds": [str(s1.id)]},
        },
        format="json",
    )
    assert stop_disruption.status_code == 201
    stop_disruption_id = stop_disruption.json()["id"]

    # After registering: only the affected line and affected stop reflect disruptions.
    lines_after = _by_code(visitor.get(LINES_URL).json()["results"])
    assert [item["id"] for item in lines_after["L10-A"]["disruptions"]] == [line_disruption_id]
    assert lines_after["L10-A"]["disruptions"][0]["status"] == "ACTIVE"
    assert lines_after["L10-A"]["disruptions"][0]["delayMinutes"] == 12
    assert lines_after["L10-B"]["disruptions"] == []

    stops_after = _by_code(visitor.get(STOPS_URL).json()["results"])
    assert [item["id"] for item in stops_after["S10-1"]["disruptions"]] == [stop_disruption_id]
    assert stops_after["S10-2"]["disruptions"] == []
    assert stops_after["S10-3"]["disruptions"] == []

    l1_detail_after = visitor.get(f"{LINES_URL}/{l1.id}/stops").json()
    assert [item["id"] for item in l1_detail_after["disruptions"]] == [line_disruption_id]
    l1_stops_after = l1_detail_after["patterns"][0]["stops"]
    assert [item["id"] for item in l1_stops_after[0]["disruptions"]] == [stop_disruption_id]
    assert l1_stops_after[1]["disruptions"] == []

    l2_detail_after = visitor.get(f"{LINES_URL}/{l2.id}/stops").json()
    assert l2_detail_after["disruptions"] == []
    assert [stop["disruptions"] for stop in l2_detail_after["patterns"][0]["stops"]] == [[], []]

    s1_lines_after = visitor.get(f"{STOPS_URL}/{s1.id}/lines").json()
    assert [item["id"] for item in s1_lines_after["disruptions"]] == [stop_disruption_id]
    assert [line["code"] for line in s1_lines_after["lines"]] == ["L10-A"]
    assert [item["id"] for item in s1_lines_after["lines"][0]["disruptions"]] == [line_disruption_id]

    s2_lines_after = visitor.get(f"{STOPS_URL}/{s2.id}/lines").json()
    assert s2_lines_after["disruptions"] == []
    s2_by_code = _by_code(s2_lines_after["lines"])
    assert [item["id"] for item in s2_by_code["L10-A"]["disruptions"]] == [line_disruption_id]
    assert s2_by_code["L10-B"]["disruptions"] == []

    assert {item["id"] for item in visitor.get(PASSENGER_DISRUPTIONS_URL).json()["results"]} == {
        line_disruption_id,
        stop_disruption_id,
    }

    # Closing both disruptions restores normal passenger views.
    assert staff.post(f"{STAFF_DISRUPTIONS_URL}/{line_disruption_id}/close").status_code == 200
    assert staff.post(f"{STAFF_DISRUPTIONS_URL}/{stop_disruption_id}/close").status_code == 200
    assert _by_code(visitor.get(LINES_URL).json()["results"])["L10-A"]["disruptions"] == []
    assert _by_code(visitor.get(STOPS_URL).json()["results"])["S10-1"]["disruptions"] == []
    s1_lines_closed = visitor.get(f"{STOPS_URL}/{s1.id}/lines").json()
    assert s1_lines_closed["disruptions"] == []
    assert s1_lines_closed["lines"][0]["disruptions"] == []


@pytest.mark.django_db
@pytest.mark.req("FR-010")
@pytest.mark.req("FR-094")
def test_active_and_planned_disruptions_only_affect_matching_services_and_periods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    clock = _MutableClock(t0)
    monkeypatch.setattr("disruptions.api.views.default_clock", clock)
    monkeypatch.setattr("network.api.views.default_clock", clock)

    staff = _login_staff()
    visitor = APIClient()

    line_active = Line.objects.create(code="LA-10", name="Active Disrupted Line")
    line_planned = Line.objects.create(code="LP-10", name="Planned Disrupted Line")
    Line.objects.create(code="LN-10", name="Normal Line")
    Stop.objects.create(code="SA-10", name="Normal Stop")
    stop_b = Stop.objects.create(code="SB-10", name="Planned Stop")

    active_end = t0 + timedelta(hours=2)
    planned_start = t0 + timedelta(hours=4)
    planned_end = t0 + timedelta(hours=6)

    active_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Morning delay",
            "delayMinutes": 10,
            "effectiveFrom": t0.isoformat(),
            "effectiveTo": active_end.isoformat(),
            "scope": {"lineIds": [str(line_active.id)]},
        },
        format="json",
    )
    assert active_resp.status_code == 201
    active_id = active_resp.json()["id"]

    planned_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DIVERSION",
            "title": "Afternoon track diversion",
            "effectiveFrom": planned_start.isoformat(),
            "effectiveTo": planned_end.isoformat(),
            "scope": {"lineIds": [str(line_planned.id)], "stopIds": [str(stop_b.id)]},
        },
        format="json",
    )
    assert planned_resp.status_code == 201
    planned_id = planned_resp.json()["id"]

    # Default passenger consultation at t0 surfaces both active and planned disruptions on their respective targets.
    default_lines = _by_code(visitor.get(LINES_URL).json()["results"])
    assert [(item["id"], item["status"]) for item in default_lines["LA-10"]["disruptions"]] == [(active_id, "ACTIVE")]
    assert [(item["id"], item["status"]) for item in default_lines["LP-10"]["disruptions"]] == [(planned_id, "PLANNED")]
    assert default_lines["LN-10"]["disruptions"] == []

    default_stops = _by_code(visitor.get(STOPS_URL).json()["results"])
    assert default_stops["SA-10"]["disruptions"] == []
    assert [(item["id"], item["status"]) for item in default_stops["SB-10"]["disruptions"]] == [(planned_id, "PLANNED")]

    # Filtering to the morning period [10:00, 12:00) reflects only the active disruption.
    morning_query = {"periodFrom": t0.isoformat(), "periodTo": active_end.isoformat()}
    morning_lines = _by_code(visitor.get(LINES_URL, morning_query).json()["results"])
    assert [item["id"] for item in morning_lines["LA-10"]["disruptions"]] == [active_id]
    assert morning_lines["LP-10"]["disruptions"] == []
    assert morning_lines["LN-10"]["disruptions"] == []

    # Filtering to the afternoon period [14:00, 16:00) reflects only the planned disruption.
    afternoon_query = {"periodFrom": planned_start.isoformat(), "periodTo": planned_end.isoformat()}
    afternoon_lines = _by_code(visitor.get(LINES_URL, afternoon_query).json()["results"])
    assert afternoon_lines["LA-10"]["disruptions"] == []
    assert [item["id"] for item in afternoon_lines["LP-10"]["disruptions"]] == [planned_id]
    assert afternoon_lines["LN-10"]["disruptions"] == []

    # Once the clock reaches the afternoon window, the planned disruption becomes ACTIVE and the expired one clears.
    clock.set(t0 + timedelta(hours=4, minutes=30))
    later_lines = _by_code(visitor.get(LINES_URL).json()["results"])
    assert later_lines["LA-10"]["disruptions"] == []
    assert [(item["id"], item["status"]) for item in later_lines["LP-10"]["disruptions"]] == [(planned_id, "ACTIVE")]
    assert later_lines["LN-10"]["disruptions"] == []


@pytest.mark.django_db
@pytest.mark.req("FR-010")
def test_network_period_filters_validate_bounds_and_openapi_schema_has_no_warnings() -> None:
    visitor = APIClient()
    now = datetime.now(UTC)

    both_params = visitor.get(LINES_URL, {"at": now.isoformat(), "periodFrom": now.isoformat()})
    assert both_params.status_code == 422
    assert both_params.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"

    inverted_period = visitor.get(
        STOPS_URL,
        {"periodFrom": (now + timedelta(hours=2)).isoformat(), "periodTo": now.isoformat()},
    )
    assert inverted_period.status_code == 422
    assert inverted_period.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"

    output = StringIO()
    call_command("spectacular", format="openapi-json", validate=True, fail_on_warn=True, stdout=output)
    schema = json.loads(output.getvalue())
    assert "disruptions" in schema["components"]["schemas"]["LineResponse"]["properties"]
    assert "disruptions" in schema["components"]["schemas"]["StopResponse"]["properties"]
    assert "disruptions" in schema["components"]["schemas"]["LineOrderedStopsResponse"]["properties"]
    assert "disruptions" in schema["components"]["schemas"]["StopLinesResponse"]["properties"]
