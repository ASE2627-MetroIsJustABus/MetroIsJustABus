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
PUBLIC_LINES_URL = "/api/core/v1/lines"
STAFF_LINES_URL = "/api/core/v1/staff/lines"


def _public_line_stops_url(line_id: uuid.UUID) -> str:
    return f"/api/core/v1/lines/{line_id}/stops"


def _staff_line_url(line_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/lines/{line_id}"


def _staff_line_deactivate_url(line_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/lines/{line_id}/deactivate"


def _staff_line_patterns_url(line_id: uuid.UUID) -> str:
    return f"/api/core/v1/staff/lines/{line_id}/patterns"


def _signed_in_client(*, email: str, role: str) -> APIClient:
    password = "pass-staff-lines-1234"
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
@pytest.mark.req("FR-071")
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_staff_lines_endpoints_deny_visitors_and_passengers() -> None:
    line = Line.objects.create(code="L-AUTH", name="Auth Line")
    stop = Stop.objects.create(code="S-AUTH-LINE", name="Auth Line Stop")
    visitor = APIClient()
    passenger = _signed_in_client(email="passenger-lines@example.com", role=RoleAssignment.Role.PASSENGER)

    requests_to_check = [
        ("get", STAFF_LINES_URL, None),
        ("post", STAFF_LINES_URL, {"code": "L-NEW", "name": "New Line"}),
        ("get", _staff_line_url(line.id), None),
        ("patch", _staff_line_url(line.id), {"name": "Renamed Line"}),
        ("post", _staff_line_deactivate_url(line.id), None),
        ("get", _staff_line_patterns_url(line.id), None),
        (
            "put",
            _staff_line_patterns_url(line.id),
            {"directionLabel": "Outbound", "stopIds": [str(stop.id)]},
        ),
    ]

    for method, url, payload in requests_to_check:
        visitor_resp = getattr(visitor, method)(url, payload, format="json")
        assert visitor_resp.status_code == 401
        assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

        passenger_resp = getattr(passenger, method)(url, payload, format="json")
        assert passenger_resp.status_code == 403
        assert passenger_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.django_db
@pytest.mark.req("FR-071")
@pytest.mark.req("FR-103")
def test_staff_can_create_edit_and_deactivate_line_and_public_reflects() -> None:
    staff = _signed_in_client(email="staff-lines@example.com", role=RoleAssignment.Role.STAFF)
    visitor = APIClient()

    create_resp = staff.post(
        STAFF_LINES_URL,
        {"code": "  L-BLUE  ", "name": "  Blue Line  "},
        format="json",
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    line_id = uuid.UUID(created["id"])
    assert created["code"] == "L-BLUE"
    assert created["name"] == "Blue Line"
    assert created["status"] == "ACTIVE"
    assert created["version"] == 1

    public_before = visitor.get(PUBLIC_LINES_URL)
    assert public_before.status_code == 200
    assert [item["code"] for item in public_before.json()["results"]] == ["L-BLUE"]

    patch_resp = staff.patch(
        _staff_line_url(line_id),
        {"name": "Blue Express"},
        format="json",
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["name"] == "Blue Express"
    assert patch_resp.json()["version"] == 2

    deactivate_resp = staff.post(_staff_line_deactivate_url(line_id))
    assert deactivate_resp.status_code == 200
    assert deactivate_resp.json()["status"] == "INACTIVE"
    assert deactivate_resp.json()["version"] == 3

    # Deactivating again is idempotent.
    deactivate_again = staff.post(_staff_line_deactivate_url(line_id))
    assert deactivate_again.status_code == 200
    assert deactivate_again.json()["status"] == "INACTIVE"
    assert deactivate_again.json()["version"] == 3

    # Public line views hide inactive lines, while staff still sees them.
    public_after = visitor.get(PUBLIC_LINES_URL)
    assert public_after.status_code == 200
    assert public_after.json()["results"] == []

    public_stops_after = visitor.get(_public_line_stops_url(line_id))
    assert public_stops_after.status_code == 404

    staff_list = staff.get(STAFF_LINES_URL)
    assert staff_list.status_code == 200
    assert len(staff_list.json()["results"]) == 1
    assert staff_list.json()["results"][0]["status"] == "INACTIVE"


@pytest.mark.django_db
@pytest.mark.req("FR-071")
def test_staff_line_rejects_duplicate_code_and_invalid_payloads() -> None:
    staff = _signed_in_client(email="staff-lines-dup@example.com", role=RoleAssignment.Role.STAFF)
    first = Line.objects.create(code="L-1", name="Line One")
    Line.objects.create(code="L-2", name="Line Two")

    dup_create = staff.post(STAFF_LINES_URL, {"code": "L-1", "name": "Duplicate"}, format="json")
    assert dup_create.status_code == 409
    assert dup_create.json()["error"]["code"] == "LINE_ALREADY_EXISTS"

    dup_patch = staff.patch(_staff_line_url(first.id), {"code": "L-2"}, format="json")
    assert dup_patch.status_code == 409
    assert dup_patch.json()["error"]["code"] == "LINE_ALREADY_EXISTS"

    blank_create = staff.post(STAFF_LINES_URL, {"code": "   ", "name": "Valid"}, format="json")
    assert blank_create.status_code == 400

    empty_patch = staff.patch(_staff_line_url(first.id), {}, format="json")
    assert empty_patch.status_code == 400

    missing_get = staff.get(_staff_line_url(uuid.uuid4()))
    assert missing_get.status_code == 404


@pytest.mark.django_db
@pytest.mark.req("FR-071")
@pytest.mark.req("FR-002")
@pytest.mark.req("FR-103")
def test_staff_can_define_and_revise_ordered_stops_and_public_view_reflects() -> None:
    staff = _signed_in_client(email="staff-patterns@example.com", role=RoleAssignment.Role.STAFF)
    visitor = APIClient()

    line = Line.objects.create(code="L-GREEN", name="Green Line")
    stop_a = Stop.objects.create(code="S-A", name="Alpha")
    stop_b = Stop.objects.create(code="S-B", name="Beta")
    stop_c = Stop.objects.create(code="S-C", name="Gamma")

    first_put = staff.put(
        _staff_line_patterns_url(line.id),
        {"directionLabel": "Outbound", "stopIds": [str(stop_a.id), str(stop_b.id)]},
        format="json",
    )
    assert first_put.status_code == 200
    assert len(first_put.json()["patterns"]) == 1
    assert first_put.json()["patterns"][0]["revision"] == 1
    assert [s["code"] for s in first_put.json()["patterns"][0]["stops"]] == ["S-A", "S-B"]

    # Update the same direction: retires rev 1 and publishes rev 2 with new order.
    second_put = staff.put(
        _staff_line_patterns_url(line.id),
        {"directionLabel": "Outbound", "stopIds": [str(stop_c.id), str(stop_b.id), str(stop_a.id)]},
        format="json",
    )
    assert second_put.status_code == 200
    patterns_payload = second_put.json()["patterns"]
    assert len(patterns_payload) == 1
    assert patterns_payload[0]["revision"] == 2
    assert [(s["position"], s["code"]) for s in patterns_payload[0]["stops"]] == [
        (1, "S-C"),
        (2, "S-B"),
        (3, "S-A"),
    ]

    # Public passenger view reflects the latest published sequence.
    public_resp = visitor.get(_public_line_stops_url(line.id))
    assert public_resp.status_code == 200
    assert public_resp.json() == second_put.json()

    # Historical revision 1 is retired and its PatternStops remain preserved.
    rev1 = RoutePattern.objects.get(line=line, direction_label="Outbound", revision=1)
    assert rev1.status == RoutePattern.Status.RETIRED
    assert PatternStop.objects.filter(pattern=rev1).count() == 2


@pytest.mark.django_db
@pytest.mark.req("FR-071")
def test_staff_line_patterns_reject_invalid_or_inactive_stop_references() -> None:
    staff = _signed_in_client(email="staff-patterns-err@example.com", role=RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="L-ERR", name="Error Line")
    active_stop = Stop.objects.create(code="S-ACT", name="Active Stop")
    inactive_stop = Stop.objects.create(code="S-INACT", name="Inactive Stop", status=Stop.Status.INACTIVE)

    unknown_stop_resp = staff.put(
        _staff_line_patterns_url(line.id),
        {"directionLabel": "Outbound", "stopIds": [str(active_stop.id), str(uuid.uuid4())]},
        format="json",
    )
    assert unknown_stop_resp.status_code == 400
    assert unknown_stop_resp.json()["error"]["code"] == "INVALID_STOP_REFERENCE"

    inactive_stop_resp = staff.put(
        _staff_line_patterns_url(line.id),
        {"directionLabel": "Outbound", "stopIds": [str(active_stop.id), str(inactive_stop.id)]},
        format="json",
    )
    assert inactive_stop_resp.status_code == 400
    assert inactive_stop_resp.json()["error"]["code"] == "INVALID_STOP_REFERENCE"

    empty_stops_resp = staff.put(
        _staff_line_patterns_url(line.id),
        {"directionLabel": "Outbound", "stopIds": []},
        format="json",
    )
    assert empty_stops_resp.status_code == 400

    assert RoutePattern.objects.filter(line=line).count() == 0


@pytest.mark.unit
@pytest.mark.req("FR-071")
def test_staff_lines_openapi_schema_validates_without_warnings() -> None:
    out = StringIO()
    call_command("spectacular", format="openapi-json", validate=True, fail_on_warn=True, stdout=out)
    schema = json.loads(out.getvalue())
    paths = schema["paths"]

    assert "/api/core/v1/staff/lines" in paths
    assert "/api/core/v1/staff/lines/{line_id}" in paths
    assert "/api/core/v1/staff/lines/{line_id}/deactivate" in paths
    assert "/api/core/v1/staff/lines/{line_id}/patterns" in paths
