"""API-boundary enforcement tests for staff-only operations (FR-101, MET-78)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuthSession, RoleAssignment, User
from accounts.services import create_user_credentials
from common.permissions import IsStaff
from disruptions.models import Disruption
from network.models import Line, RoutePattern, Stop
from schedules.models import Holiday, Schedule, ScheduledTrip, ScheduleVariant

LOGIN_URL = "/api/core/v1/auth/login"
STAFF_ROUTE_PREFIX = "api/core/v1/staff/"


@dataclass(frozen=True)
class StaffFixtures:
    """Minimal domain entities needed to address every staff endpoint."""

    stop: Stop
    line: Line
    holiday: Holiday
    schedule: Schedule
    variant: ScheduleVariant
    trip: ScheduledTrip
    disruption: Disruption


def _iter_url_routes(patterns: list[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Recursively yield `(route_pattern, callback)` pairs for all Django URL patterns."""
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _iter_url_routes(entry.url_patterns, f"{prefix}{entry.pattern}")
        elif isinstance(entry, URLPattern):
            yield f"{prefix}{entry.pattern}", entry.callback


def _iter_staff_routes() -> Iterator[tuple[str, type[Any]]]:
    """Yield `(route_pattern, view_class)` for every registered staff API route."""
    resolver = get_resolver()
    for route, callback in _iter_url_routes(resolver.url_patterns):
        if route.startswith(STAFF_ROUTE_PREFIX):
            view_class = getattr(callback, "view_class", None)
            yield route, view_class


def _sign_in_as(*, email: str, role: str) -> tuple[APIClient, User]:
    """Provision an active user with `role` and return an authenticated `APIClient`."""
    password = "pass-aaaa-1111"
    user = create_user_credentials(
        email=email,
        raw_password=password,
        full_name=f"Boundary {role.title()}",
        role=role,
    )
    anon = APIClient()
    resp = anon.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert resp.status_code == 200
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.json()['accessToken']}")
    return client, user


def _build_staff_fixtures(staff_user: User) -> StaffFixtures:
    """Create minimal persisted records so parameterized staff routes resolve."""
    now = timezone.now()
    stop = Stop.objects.create(code="BND-S1", name="Boundary Stop")
    line = Line.objects.create(code="BND-L1", name="Boundary Line")
    pattern = RoutePattern.objects.create(line=line, direction_label="Outbound")
    holiday = Holiday.objects.create(service_date=date(2026, 12, 25), name="Boundary Holiday")
    schedule = Schedule.objects.create(line=line, name="Boundary Schedule")
    variant = ScheduleVariant.objects.create(
        schedule=schedule,
        code="WEEKDAYS",
        name="Weekdays",
        condition_type=ScheduleVariant.ConditionType.WEEKLY,
        weekdays=[1, 2, 3, 4, 5],
    )
    trip = ScheduledTrip.objects.create(
        variant=variant,
        pattern=pattern,
        public_identifier="BND-T1",
        start_time=time(8, 0),
    )
    disruption = Disruption.objects.create(
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Boundary Delay",
        delay_minutes=5,
        status=Disruption.Status.ACTIVE,
        effective_from=now,
        effective_to=now + timedelta(hours=1),
        source=Disruption.Source.STAFF,
        author_id=staff_user.id,
    )
    return StaffFixtures(
        stop=stop,
        line=line,
        holiday=holiday,
        schedule=schedule,
        variant=variant,
        trip=trip,
        disruption=disruption,
    )


def _staff_endpoint_cases(fixtures: StaffFixtures) -> dict[str, list[tuple[str, str]]]:
    """Return every staff route pattern mapped to its concrete `(http_method, url)` checks."""
    s_id = fixtures.stop.id
    l_id = fixtures.line.id
    h_id = fixtures.holiday.id
    sc_id = fixtures.schedule.id
    v_id = fixtures.variant.id
    t_id = fixtures.trip.id
    d_id = fixtures.disruption.id
    return {
        "api/core/v1/staff/stops": [("get", "/api/core/v1/staff/stops"), ("post", "/api/core/v1/staff/stops")],
        "api/core/v1/staff/stops/<uuid:stop_id>": [
            ("get", f"/api/core/v1/staff/stops/{s_id}"),
            ("patch", f"/api/core/v1/staff/stops/{s_id}"),
        ],
        "api/core/v1/staff/stops/<uuid:stop_id>/deactivate": [
            ("post", f"/api/core/v1/staff/stops/{s_id}/deactivate"),
        ],
        "api/core/v1/staff/lines": [("get", "/api/core/v1/staff/lines"), ("post", "/api/core/v1/staff/lines")],
        "api/core/v1/staff/lines/<uuid:line_id>": [
            ("get", f"/api/core/v1/staff/lines/{l_id}"),
            ("patch", f"/api/core/v1/staff/lines/{l_id}"),
        ],
        "api/core/v1/staff/lines/<uuid:line_id>/deactivate": [
            ("post", f"/api/core/v1/staff/lines/{l_id}/deactivate"),
        ],
        "api/core/v1/staff/lines/<uuid:line_id>/patterns": [
            ("get", f"/api/core/v1/staff/lines/{l_id}/patterns"),
            ("put", f"/api/core/v1/staff/lines/{l_id}/patterns"),
        ],
        "api/core/v1/staff/holidays": [
            ("get", "/api/core/v1/staff/holidays"),
            ("post", "/api/core/v1/staff/holidays"),
        ],
        "api/core/v1/staff/holidays/<uuid:holiday_id>": [
            ("get", f"/api/core/v1/staff/holidays/{h_id}"),
            ("patch", f"/api/core/v1/staff/holidays/{h_id}"),
        ],
        "api/core/v1/staff/holidays/<uuid:holiday_id>/deactivate": [
            ("post", f"/api/core/v1/staff/holidays/{h_id}/deactivate"),
        ],
        "api/core/v1/staff/schedules": [
            ("get", "/api/core/v1/staff/schedules"),
            ("post", "/api/core/v1/staff/schedules"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>": [
            ("get", f"/api/core/v1/staff/schedules/{sc_id}"),
            ("patch", f"/api/core/v1/staff/schedules/{sc_id}"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/publish": [
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/publish"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/retire": [
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/retire"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/revise": [
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/revise"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/variants": [
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/variants"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>": [
            ("patch", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/deactivate": [
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}/deactivate"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/trips": [
            ("get", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}/trips"),
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}/trips"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/trips/<uuid:trip_id>": [
            ("get", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}/trips/{t_id}"),
            ("patch", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}/trips/{t_id}"),
        ],
        "api/core/v1/staff/schedules/<uuid:schedule_id>/variants/<uuid:variant_id>/trips/<uuid:trip_id>/deactivate": [
            ("post", f"/api/core/v1/staff/schedules/{sc_id}/variants/{v_id}/trips/{t_id}/deactivate"),
        ],
        "api/core/v1/staff/lines/<uuid:line_id>/schedule-resolution": [
            ("get", f"/api/core/v1/staff/lines/{l_id}/schedule-resolution"),
        ],
        "api/core/v1/staff/disruptions": [
            ("get", "/api/core/v1/staff/disruptions"),
            ("post", "/api/core/v1/staff/disruptions"),
        ],
        "api/core/v1/staff/disruptions/<uuid:disruption_id>": [
            ("get", f"/api/core/v1/staff/disruptions/{d_id}"),
            ("patch", f"/api/core/v1/staff/disruptions/{d_id}"),
        ],
        "api/core/v1/staff/disruptions/<uuid:disruption_id>/extend": [
            ("post", f"/api/core/v1/staff/disruptions/{d_id}/extend"),
        ],
        "api/core/v1/staff/disruptions/<uuid:disruption_id>/close": [
            ("post", f"/api/core/v1/staff/disruptions/{d_id}/close"),
        ],
        "api/core/v1/staff/disruptions/<uuid:disruption_id>/history": [
            ("get", f"/api/core/v1/staff/disruptions/{d_id}/history"),
        ],
        "api/core/v1/staff/audit": [
            ("get", "/api/core/v1/staff/audit"),
        ],
    }


def _assert_denied_at_boundary(visitor: APIClient, passenger: APIClient, *, method: str, url: str) -> None:
    """Assert that both visitor (401) and passenger (403) are rejected at the API boundary."""
    body = {} if method in {"post", "patch", "put"} else None

    visitor_resp = getattr(visitor, method)(url, body, format="json")
    assert visitor_resp.status_code == 401, f"Expected 401 for visitor on {method.upper()} {url}"
    assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

    passenger_resp = getattr(passenger, method)(url, body, format="json")
    assert passenger_resp.status_code == 403, f"Expected 403 for passenger on {method.upper()} {url}"
    assert passenger_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.unit
@pytest.mark.req("FR-101")
def test_all_staff_routes_declare_is_staff_permission() -> None:
    """Ensure every URL under `/api/core/v1/staff/` explicitly enforces `IsStaff`."""
    staff_routes = list(_iter_staff_routes())
    assert staff_routes, "Expected at least one registered staff route."

    for route, view_class in staff_routes:
        assert view_class is not None, f"Staff route {route} is missing a DRF view_class."
        assert list(getattr(view_class, "permission_classes", [])) == [IsStaff], (
            f"Staff route {route} ({view_class.__name__}) must declare permission_classes = [IsStaff]."
        )


@pytest.mark.django_db
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_all_staff_endpoints_deny_visitors_and_passengers_at_api_boundary() -> None:
    """Verify every implemented staff endpoint rejects visitors (401) and passengers (403)."""
    visitor = APIClient()
    passenger, _ = _sign_in_as(email="boundary-pax@example.com", role=RoleAssignment.Role.PASSENGER)
    staff, staff_user = _sign_in_as(email="boundary-staff@example.com", role=RoleAssignment.Role.STAFF)
    fixtures = _build_staff_fixtures(staff_user)

    cases = _staff_endpoint_cases(fixtures)
    discovered_routes = {route for route, _ in _iter_staff_routes()}
    assert discovered_routes == set(cases.keys()), (
        "Registered staff routes changed; update _staff_endpoint_cases to cover all staff endpoints."
    )

    for calls in cases.values():
        for method, url in calls:
            _assert_denied_at_boundary(visitor, passenger, method=method, url=url)
            if method == "get":
                staff_resp = staff.get(url)
                assert staff_resp.status_code not in {401, 403}, (
                    f"Authenticated staff was denied on GET {url} with {staff_resp.status_code}."
                )


@pytest.mark.django_db
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_disabled_staff_account_and_revoked_session_are_rejected_on_staff_endpoints() -> None:
    """Verify disabled staff users and revoked staff sessions fail with 401 on staff endpoints."""
    staff, staff_user = _sign_in_as(email="disabled-staff@example.com", role=RoleAssignment.Role.STAFF)
    assert staff.get("/api/core/v1/staff/stops").status_code == 200

    staff_user.status = User.Status.DISABLED
    staff_user.save(update_fields=["status", "updated_at"])
    disabled_resp = staff.get("/api/core/v1/staff/stops")
    assert disabled_resp.status_code == 401
    assert disabled_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

    staff_user.status = User.Status.ACTIVE
    staff_user.save(update_fields=["status", "updated_at"])
    AuthSession.objects.filter(user=staff_user, revoked_at__isnull=True).update(revoked_at=timezone.now())
    revoked_resp = staff.get("/api/core/v1/staff/stops")
    assert revoked_resp.status_code == 401
    assert revoked_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"
