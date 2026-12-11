"""MET-200 NI-13: a stop order's stops carry `patternStopId`, so an API client can create trips on it."""

import secrets
import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from network.models import PatternStop, RoutePattern

LOGIN_URL = "/api/core/v1/auth/login"
STAFF = "/api/core/v1/staff"


def _staff_client() -> APIClient:
    password = secrets.token_hex(16)  # generated, never a literal (gitleaks)
    create_user_credentials(
        email="staff-met200@example.com",
        raw_password=password,
        full_name="MET-200 Staff",
        role=RoleAssignment.Role.STAFF,
    )
    client = APIClient()
    login = client.post(LOGIN_URL, {"email": "staff-met200@example.com", "password": password}, format="json")
    assert login.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.json()['accessToken']}")
    return client


def _create(client: APIClient, path: str, body: dict[str, object]) -> dict[str, object]:
    response = client.post(f"{STAFF}/{path}", body, format="json")
    assert response.status_code == 201, response.content
    return response.json()


def _line_with_stop_order(client: APIClient) -> tuple[str, dict[str, object]]:
    """Create two stops, a line and one stop order, all through the staff API."""
    stop_ids = [_create(client, "stops", {"code": f"M200-{n}", "name": f"Stop {n}"})["id"] for n in (1, 2, 3)]
    line_id = str(_create(client, "lines", {"code": "M200-L", "name": "MET-200 line"})["id"])
    response = client.put(
        f"{STAFF}/lines/{line_id}/patterns", {"directionLabel": "P-S Stop 3", "stopIds": stop_ids}, format="json"
    )
    assert response.status_code == 200, response.content
    pattern = next(p for p in response.json()["patterns"] if p["directionLabel"] == "P-S Stop 3")
    return line_id, pattern


@pytest.mark.django_db
@pytest.mark.req("FR-071")
@pytest.mark.req("NFR-006")
def test_staff_stop_order_response_carries_the_pattern_stop_ids() -> None:
    client = _staff_client()
    _, pattern = _line_with_stop_order(client)

    expected = {
        ps.position: str(ps.id) for ps in PatternStop.objects.filter(pattern=RoutePattern.objects.get(id=pattern["id"]))
    }
    assert [s["patternStopId"] for s in pattern["stops"]] == [expected[1], expected[2], expected[3]]
    assert {"position", "stopId", "code", "name", "disruptions"} <= set(pattern["stops"][0])


@pytest.mark.django_db
@pytest.mark.req("FR-002")
@pytest.mark.req("NFR-006")
def test_public_line_stops_response_carries_the_same_pattern_stop_ids() -> None:
    client = _staff_client()
    line_id, pattern = _line_with_stop_order(client)

    public = APIClient().get(f"/api/core/v1/lines/{line_id}/stops")

    assert public.status_code == 200
    public_pattern = next(p for p in public.json()["patterns"] if p["id"] == pattern["id"])
    assert [s["patternStopId"] for s in public_pattern["stops"]] == [s["patternStopId"] for s in pattern["stops"]]
    assert all(uuid.UUID(s["patternStopId"]) for s in public_pattern["stops"])


@pytest.mark.django_db
@pytest.mark.req("FR-073")
def test_trip_can_be_created_using_only_ids_returned_by_the_api() -> None:
    client = _staff_client()
    line_id, pattern = _line_with_stop_order(client)
    schedule = _create(client, "schedules", {"lineId": line_id, "name": "Snapshot", "validFrom": "2026-12-11"})
    variant = _create(
        client,
        f"schedules/{schedule['id']}/variants",
        {"code": "DU", "name": "Weekdays", "conditionType": "WEEKLY", "weekdays": [1, 2, 3, 4, 5]},
    )
    stop_times = [
        {"patternStopId": s["patternStopId"], "arrivalOffsetMinutes": 2 * i, "departureOffsetMinutes": 2 * i}
        for i, s in enumerate(pattern["stops"])
    ]

    trip = _create(
        client,
        f"schedules/{schedule['id']}/variants/{variant['id']}/trips",
        {"patternId": pattern["id"], "publicIdentifier": "u1-DU-0-1", "startTime": "05:50:00", "stopTimes": stop_times},
    )

    assert [st["patternStopId"] for st in trip["stopTimes"]] == [s["patternStopId"] for s in pattern["stops"]]
    assert [st["departureTime"] for st in trip["stopTimes"]] == ["05:50:00", "05:52:00", "05:54:00"]
