"""NFR-050: every endpoint is either protected by authentication and role on the server, or explicitly public.

Walks the URL resolver and lists every DRF view and HTTP method. An endpoint needs either a role permission class
from PROTECTING, or an entry in PUBLIC with a reason. A new endpoint without that decision fails this test.
Every protected endpoint must answer an anonymous visitor with 401 and enforce passenger/staff role boundaries
(FR-100, FR-101).
"""

import re
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient
from rest_framework.views import APIView

pytestmark = [pytest.mark.req("NFR-050")]

PROTECTING = {"DenyAll", "IsAuthenticatedRole", "IsPassenger", "IsStaff"}

# (route, METHOD) -> reason. "*" marks plain Django views (no DRF permission classes).
PUBLIC: dict[tuple[str, str], str] = {
    ("health/live", "*"): "liveness probe, no data (NFR-071)",
    (
        "health/version",
        "*",
    ): "build identity only: revision, CI run id, build time, image; format-checked values (NFR-094)",
    ("health/ready", "*"): "readiness probe, reports only which dependency is unavailable (NFR-071)",
    ("api/occupancy/v1/schema", "GET"): "OpenAPI schema (SERVE_PERMISSIONS)",
    (
        "api/occupancy/v1/trips/<uuid:trip_id>/expected-crowding",
        "GET",
    ): "Public coarse historical expected-crowding level without operational counts (A-11, FR-053)",
}


def _routes(patterns: list[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _routes(entry.url_patterns, f"{prefix}{entry.pattern}")
        elif isinstance(entry, URLPattern):
            yield f"{prefix}{entry.pattern}", entry.callback


def endpoints() -> list[tuple[str, str, Any]]:
    """Every (route, METHOD, view) the service exposes; plain Django views are reported with method '*'."""
    found: list[tuple[str, str, Any]] = []
    for route, callback in _routes(get_resolver().url_patterns):
        view = getattr(callback, "view_class", None) or getattr(callback, "cls", None)
        if view is None or not issubclass(view, APIView):
            found.append((route, "*", callback))
            continue
        for method in view.http_method_names:
            if method not in ("head", "options", "trace") and hasattr(view, method):
                found.append((route, method.upper(), view))
    return found


def _concrete(route: str) -> str:
    def value(match: re.Match[str]) -> str:
        return {"uuid": str(uuid.uuid4()), "int": "1"}.get(match.group(1) or "str", "x")

    return "/" + re.sub(r"<(?:(\w+):)?\w+>", value, route)


def _decisions() -> tuple[list[str], list[tuple[str, str, Any]]]:
    unprotected: list[str] = []
    protected: list[tuple[str, str, Any]] = []
    for route, method, view in endpoints():
        if (route, method) in PUBLIC:
            continue
        names = {cls.__name__ for cls in getattr(view, "permission_classes", [])}
        if method == "*" or not names or not names <= PROTECTING:
            unprotected.append(f"{method} /{route} (permissions: {sorted(names) or 'none'})")
        else:
            protected.append((route, method, view))
    return unprotected, protected


def test_every_endpoint_is_protected_by_role_or_explicitly_public() -> None:
    unprotected, _ = _decisions()
    assert not unprotected, (
        "Endpoints without an authorization decision (add a role permission class, or list them in PUBLIC "
        "with a reason):\n" + "\n".join(unprotected)
    )


def test_public_allowlist_has_no_stale_entries() -> None:
    existing = {(route, method) for route, method, _ in endpoints()}
    assert not set(PUBLIC) - existing, f"PUBLIC lists endpoints that no longer exist: {sorted(set(PUBLIC) - existing)}"


@pytest.mark.django_db
def test_visitor_gets_401_on_every_protected_endpoint() -> None:
    client = APIClient()
    wrong: list[str] = []
    _, protected = _decisions()
    for route, method, _view in protected:
        response = getattr(client, method.lower())(_concrete(route), {}, format="json")
        if response.status_code != 401:
            wrong.append(f"{method} /{route} -> {response.status_code}")
    assert protected, "no protected endpoints found; the inventory is not walking the URLconf"
    assert not wrong, "visitor not rejected with 401:\n" + "\n".join(wrong)


@pytest.mark.django_db
@pytest.mark.req("NFR-050")
@pytest.mark.req("FR-100")
@pytest.mark.req("FR-101")
def test_passenger_is_denied_on_every_staff_and_deny_all_endpoint(
    passenger_client: Callable[[uuid.UUID], APIClient],
) -> None:
    passenger = passenger_client(uuid.uuid4())
    _, protected = _decisions()
    checked = 0
    wrong: list[str] = []
    for route, method, view in protected:
        names = {cls.__name__ for cls in getattr(view, "permission_classes", [])}
        if names <= {"IsStaff", "DenyAll"}:
            checked += 1
            response = getattr(passenger, method.lower())(_concrete(route), {}, format="json")
            if response.status_code != 403:
                wrong.append(f"{method} /{route} -> {response.status_code}")
    assert checked > 0, "no staff-protected endpoints found"
    assert not wrong, "passenger not rejected with 403:\n" + "\n".join(wrong)


@pytest.mark.django_db
@pytest.mark.req("NFR-050")
@pytest.mark.req("FR-100")
@pytest.mark.req("FR-101")
def test_representative_staff_endpoints_enforce_visitor_passenger_and_staff_roles(
    passenger_client: Callable[[uuid.UUID], APIClient],
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    visitor = APIClient()
    passenger = passenger_client(uuid.uuid4())
    staff = staff_client(uuid.uuid4())

    for path in (
        "/api/occupancy/v1/staff/trips",
        "/api/occupancy/v1/staff/vehicle-types",
        "/api/occupancy/v1/staff/usage/stops",
    ):
        assert visitor.get(path).status_code == 401
        assert passenger.get(path).status_code == 403
        assert staff.get(path).status_code == 200
