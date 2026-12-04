"""E2E-07 role authorisation and boundary integrity tests for core-backend (MET-184)."""

from __future__ import annotations

from typing import Any

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.models import Disruption
from network.models import Stop

pytestmark = [pytest.mark.django_db]

LOGIN_URL = "/api/core/v1/auth/login"
SESSION_URL = "/api/core/v1/auth/session"
STAFF_STOPS_URL = "/api/core/v1/staff/stops"
STAFF_LINES_URL = "/api/core/v1/staff/lines"
STAFF_DISRUPTIONS_URL = "/api/core/v1/staff/disruptions"


def _sign_in(*, email: str, role: str) -> APIClient:
    """Provision an ephemeral test user and return an authenticated APIClient."""
    raw_secret = "test-pass-e2e-07"
    create_user_credentials(
        email=email,
        raw_password=raw_secret,
        full_name=f"E2E07 {role.title()}",
        role=role,
    )
    resp = APIClient().post(LOGIN_URL, {"email": email, "password": raw_secret}, format="json")
    assert resp.status_code == 200
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.json()['accessToken']}")
    return client


def _assert_denied(
    client: APIClient,
    *,
    method: str,
    url: str,
    status_code: int,
    error_code: str,
    payload: dict[str, Any] | None = None,
    forbidden_text: str | None = None,
) -> None:
    """Assert denial status, error code, and absence of protected content in the body."""
    resp = getattr(client, method)(url, payload, format="json")
    assert resp.status_code == status_code
    assert resp.json()["error"]["code"] == error_code
    if forbidden_text:
        assert forbidden_text not in resp.content.decode("utf-8")


@pytest.mark.req("E2E-07", "FR-100", "FR-101", "NFR-050")
def test_e2e_07_visitor_passenger_staff_core_operations() -> None:
    """Verify allowed and rejected core-backend operations across visitor, passenger, and staff."""
    visitor = APIClient()
    passenger = _sign_in(email="e2e07-pax@example.com", role=RoleAssignment.Role.PASSENGER)
    staff = _sign_in(email="e2e07-staff@example.com", role=RoleAssignment.Role.STAFF)

    # 1. Representative allowed operations per role.
    assert visitor.get("/api/core/v1/network/stops").status_code == 200
    assert visitor.get("/api/core/v1/auth/jwks").status_code == 200

    pax_session = passenger.get(SESSION_URL)
    assert pax_session.status_code == 200
    assert pax_session.json()["role"] == RoleAssignment.Role.PASSENGER

    staff_session = staff.get(SESSION_URL)
    assert staff_session.status_code == 200
    assert staff_session.json()["role"] == RoleAssignment.Role.STAFF

    create_stop = staff.post(
        STAFF_STOPS_URL,
        {"code": "E2E07-S1", "name": "Central Terminal"},
        format="json",
    )
    assert create_stop.status_code == 201
    stop_id = create_stop.json()["id"]

    create_disruption = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "disruptionType": "DELAY",
            "title": "Internal Dispatch Note E2E07",
            "delayMinutes": 10,
            "effectiveFrom": timezone.now().isoformat(),
            "scopes": [{"scopeType": "STOP", "stopId": stop_id}],
        },
        format="json",
    )
    assert create_disruption.status_code == 201
    disruption_id = create_disruption.json()["id"]

    stop_count_before = Stop.objects.count()
    disruption_count_before = Disruption.objects.count()

    # 2. Visitor and passenger rejections on protected endpoints leave state untouched.
    _assert_denied(visitor, method="get", url=SESSION_URL, status_code=401, error_code="NOT_AUTHENTICATED")

    protected_calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", STAFF_STOPS_URL, None),
        ("post", STAFF_STOPS_URL, {"code": "UNAUTHORIZED", "name": "Rogue Stop"}),
        ("patch", f"{STAFF_STOPS_URL}/{stop_id}", {"name": "Tampered Stop"}),
        ("get", STAFF_LINES_URL, None),
        ("get", f"{STAFF_DISRUPTIONS_URL}/{disruption_id}", None),
        ("post", f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/close", {}),
    ]
    for method, url, payload in protected_calls:
        _assert_denied(
            visitor,
            method=method,
            url=url,
            status_code=401,
            error_code="NOT_AUTHENTICATED",
            payload=payload,
            forbidden_text="Internal Dispatch Note E2E07",
        )
        _assert_denied(
            passenger,
            method=method,
            url=url,
            status_code=403,
            error_code="PERMISSION_DENIED",
            payload=payload,
            forbidden_text="Internal Dispatch Note E2E07",
        )

    assert Stop.objects.count() == stop_count_before
    assert Stop.objects.get(id=stop_id).name == "Central Terminal"
    assert Disruption.objects.count() == disruption_count_before
    assert Disruption.objects.get(id=disruption_id).status == Disruption.Status.ACTIVE
