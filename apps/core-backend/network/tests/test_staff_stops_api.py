import json
import uuid
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from network.models import Line, PatternStop, RoutePattern, Stop

LOGIN_URL = "/api/core/v1/auth/login"
PUBLIC_STOPS_URL = "/api/core/v1/stops"
STAFF_STOPS_URL = "/api/core/v1/staff/stops"


def _staff_stop_url(stop_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/stops/{stop_id}"


def _staff_stop_deactivate_url(stop_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/stops/{stop_id}/deactivate"


def _signed_in_client(*, email: str, role: str) -> APIClient:
    password = "pass-staff-stops-1234"
    create_user_credentials(
        email=email,
        raw_password=password,
        full_name=f"Test {role}",
        role=role,
    )
    client = APIClient()
    login_resp = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert login_resp.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['accessToken']}")
    return authed


@pytest.mark.django_db
@pytest.mark.req("FR-070")
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_staff_stops_endpoints_deny_visitors_and_passengers() -> None:
    stop = Stop.objects.create(code="S-AUTH", name="Auth Stop")
    visitor = APIClient()
    passenger = _signed_in_client(email="passenger-stops@example.com", role=RoleAssignment.Role.PASSENGER)

    requests_to_check = [
        ("get", STAFF_STOPS_URL, None),
        ("post", STAFF_STOPS_URL, {"code": "S-NEW", "name": "New Stop"}),
        ("get", _staff_stop_url(stop.id), None),
        ("patch", _staff_stop_url(stop.id), {"name": "Renamed"}),
        ("post", _staff_stop_deactivate_url(stop.id), None),
    ]

    for method, url, payload in requests_to_check:
        visitor_resp = getattr(visitor, method)(url, payload, format="json")
        assert visitor_resp.status_code == 401
        assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

        passenger_resp = getattr(passenger, method)(url, payload, format="json")
        assert passenger_resp.status_code == 403
        assert passenger_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.django_db
@pytest.mark.req("FR-070")
@pytest.mark.req("FR-001")
def test_staff_can_create_stop_and_public_query_reflects_it() -> None:
    staff = _signed_in_client(email="staff-create@example.com", role=RoleAssignment.Role.STAFF)

    create_resp = staff.post(
        STAFF_STOPS_URL,
        {"code": " S-EST ", "name": " Estacao Nova "},
        format="json",
        HTTP_X_CORRELATION_ID="corr-stop-create",
    )

    assert create_resp.status_code == 201
    assert create_resp["X-Correlation-Id"] == "corr-stop-create"
    body = create_resp.json()
    assert body["code"] == "S-EST"
    assert body["name"] == "Estacao Nova"
    assert body["status"] == Stop.Status.ACTIVE
    assert body["version"] == 1

    public_resp = APIClient().get(PUBLIC_STOPS_URL)
    assert public_resp.status_code == 200
    assert [(s["id"], s["code"], s["name"]) for s in public_resp.json()["results"]] == [
        (body["id"], "S-EST", "Estacao Nova")
    ]

    dup_resp = staff.post(STAFF_STOPS_URL, {"code": "S-EST", "name": "Duplicate"}, format="json")
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "STOP_ALREADY_EXISTS"

    blank_resp = staff.post(STAFF_STOPS_URL, {"code": "   ", "name": "Valid"}, format="json")
    assert blank_resp.status_code == 400
    assert blank_resp.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.django_db
@pytest.mark.req("FR-070")
@pytest.mark.req("FR-001")
@pytest.mark.req("FR-002")
def test_staff_can_edit_stop_and_changes_reflect_in_network_queries() -> None:
    staff = _signed_in_client(email="staff-edit@example.com", role=RoleAssignment.Role.STAFF)
    stop_a = Stop.objects.create(code="S-A", name="Stop A")
    Stop.objects.create(code="S-B", name="Stop B")
    line = Line.objects.create(code="L1", name="Line 1")
    pattern = RoutePattern.objects.create(line=line, direction_label="Outbound", revision=1)
    PatternStop.objects.create(pattern=pattern, stop=stop_a, position=1)

    patch_resp = staff.patch(
        _staff_stop_url(stop_a.id),
        {"code": "S-A1", "name": "Stop A Renamed"},
        format="json",
    )
    assert patch_resp.status_code == 200
    body = patch_resp.json()
    assert body["code"] == "S-A1"
    assert body["name"] == "Stop A Renamed"
    assert body["version"] == 2

    public_stops = APIClient().get(PUBLIC_STOPS_URL).json()["results"]
    assert any(item["id"] == str(stop_a.id) and item["code"] == "S-A1" for item in public_stops)

    line_stops = APIClient().get(f"/api/core/v1/lines/{line.id}/stops").json()
    assert line_stops["patterns"][0]["stops"][0]["name"] == "Stop A Renamed"

    dup_resp = staff.patch(_staff_stop_url(stop_a.id), {"code": "S-B"}, format="json")
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "STOP_ALREADY_EXISTS"

    empty_resp = staff.patch(_staff_stop_url(stop_a.id), {}, format="json")
    assert empty_resp.status_code == 400
    assert empty_resp.json()["error"]["code"] == "VALIDATION_ERROR"

    missing_resp = staff.patch(_staff_stop_url(uuid.uuid4()), {"name": "Ghost"}, format="json")
    assert missing_resp.status_code == 404
    assert missing_resp.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.django_db
@pytest.mark.req("FR-070")
@pytest.mark.req("FR-103")
def test_staff_can_deactivate_stop_preserving_pattern_history() -> None:
    staff = _signed_in_client(email="staff-deact@example.com", role=RoleAssignment.Role.STAFF)
    stop = Stop.objects.create(code="S-DEP", name="Deprecated Stop")
    line = Line.objects.create(code="L-HIST", name="Historic Line")
    pattern = RoutePattern.objects.create(line=line, direction_label="Outbound", revision=1)
    PatternStop.objects.create(pattern=pattern, stop=stop, position=1)

    deact_resp = staff.post(_staff_stop_deactivate_url(stop.id))
    assert deact_resp.status_code == 200
    assert deact_resp.json()["status"] == Stop.Status.INACTIVE
    assert deact_resp.json()["version"] == 2

    # Idempotent second deactivation does not bump version again.
    deact_again = staff.post(_staff_stop_deactivate_url(stop.id))
    assert deact_again.status_code == 200
    assert deact_again.json()["status"] == Stop.Status.INACTIVE
    assert deact_again.json()["version"] == 2

    # Public stop listing excludes inactive stops, while staff listing retains them.
    public_ids = [item["id"] for item in APIClient().get(PUBLIC_STOPS_URL).json()["results"]]
    assert str(stop.id) not in public_ids

    staff_list = staff.get(STAFF_STOPS_URL).json()["results"]
    assert any(item["id"] == str(stop.id) and item["status"] == Stop.Status.INACTIVE for item in staff_list)

    detail_resp = staff.get(_staff_stop_url(stop.id))
    assert detail_resp.status_code == 200
    assert detail_resp.json()["status"] == Stop.Status.INACTIVE

    # Historical route pattern reference remains intact.
    assert PatternStop.objects.filter(stop=stop).count() == 1

    missing_resp = staff.post(_staff_stop_deactivate_url(uuid.uuid4()))
    assert missing_resp.status_code == 404
    assert missing_resp.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.unit
@pytest.mark.req("FR-070")
def test_openapi_schema_includes_staff_stops_endpoints_without_warnings() -> None:
    output = StringIO()
    call_command("spectacular", format="openapi-json", validate=True, fail_on_warn=True, stdout=output)
    schema = json.loads(output.getvalue())

    assert "get" in schema["paths"][STAFF_STOPS_URL]
    assert "post" in schema["paths"][STAFF_STOPS_URL]
    assert "get" in schema["paths"]["/api/core/v1/staff/stops/{stop_id}"]
    assert "patch" in schema["paths"]["/api/core/v1/staff/stops/{stop_id}"]
    assert "post" in schema["paths"]["/api/core/v1/staff/stops/{stop_id}/deactivate"]
