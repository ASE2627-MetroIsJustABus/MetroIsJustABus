import uuid
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from django.urls import URLPattern, URLResolver, get_resolver

from common.auth import AuthenticatedUser, AuthenticatedValidatorDevice
from common.permissions import DenyAll, IsPassenger, IsStaff, IsValidatorDevice


def _iter_url_routes(patterns: list[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Recursively yield `(route_pattern, callback)` pairs for all Django URL patterns."""
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _iter_url_routes(entry.url_patterns, f"{prefix}{entry.pattern}")
        elif isinstance(entry, URLPattern):
            yield f"{prefix}{entry.pattern}", entry.callback


@pytest.mark.unit
@pytest.mark.req("FR-102")
def test_all_private_ticketing_routes_declare_is_passenger_permission() -> None:
    """Ensure every passenger-private ticket and purchase route enforces `IsPassenger`."""
    private_prefixes = ("api/ticketing/v1/tickets", "api/ticketing/v1/purchases")
    discovered: dict[str, type[Any]] = {}
    for route, callback in _iter_url_routes(get_resolver().url_patterns):
        if route.startswith(private_prefixes):
            discovered[route] = getattr(callback, "view_class", None)

    assert set(discovered.keys()) == {
        "api/ticketing/v1/tickets",
        "api/ticketing/v1/tickets/<uuid:ticket_id>",
        "api/ticketing/v1/purchases",
        "api/ticketing/v1/purchases/<uuid:purchase_id>",
    }
    for route, view_class in discovered.items():
        assert view_class is not None
        assert list(getattr(view_class, "permission_classes", [])) == [IsPassenger], (
            f"Route {route} must enforce IsPassenger."
        )


@pytest.mark.unit
@pytest.mark.req("FR-101")
def test_all_staff_ticketing_routes_declare_is_staff_permission() -> None:
    """Ensure every staff ticketing route enforces `IsStaff`."""
    discovered: dict[str, type[Any]] = {}
    for route, callback in _iter_url_routes(get_resolver().url_patterns):
        if route.startswith("api/ticketing/v1/staff/"):
            discovered[route] = getattr(callback, "view_class", None)

    assert set(discovered.keys()) == {
        "api/ticketing/v1/staff/ticket-types",
        "api/ticketing/v1/staff/ticket-types/<uuid:ticket_type_id>",
        "api/ticketing/v1/staff/ticket-types/<uuid:ticket_type_id>/retire",
        "api/ticketing/v1/staff/usage/sales",
        "api/ticketing/v1/staff/tickets/<uuid:ticket_id>",
        "api/ticketing/v1/staff/tickets/<uuid:ticket_id>/validations",
        "api/ticketing/v1/staff/audit",
        "api/ticketing/v1/staff/validations",  # FR-104 (MET-81)
    }
    for route, view_class in discovered.items():
        assert view_class is not None
        assert list(getattr(view_class, "permission_classes", [])) == [IsStaff], (
            f"Staff route {route} must enforce IsStaff."
        )


@pytest.mark.unit
@pytest.mark.req("NFR-050")
def test_deny_all_always_returns_false() -> None:
    """Verify the fail-closed default permission denies every request."""
    assert DenyAll().has_permission(MagicMock(), MagicMock()) is False


@pytest.mark.unit
@pytest.mark.req("FR-100")
@pytest.mark.req("NFR-050")
def test_is_passenger_allows_only_passenger_role() -> None:
    """Verify IsPassenger grants access solely to authenticated passengers."""
    permission = IsPassenger()
    view = MagicMock()

    passenger_req = MagicMock(user=AuthenticatedUser(id=uuid.uuid4(), role="passenger"))
    staff_req = MagicMock(user=AuthenticatedUser(id=uuid.uuid4(), role="staff"))

    assert permission.has_permission(passenger_req, view) is True
    assert permission.has_permission(staff_req, view) is False
    assert permission.has_permission(MagicMock(user=None), view) is False


@pytest.mark.unit
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_is_staff_allows_only_staff_role() -> None:
    """Verify IsStaff grants access solely to authenticated operational staff."""
    permission = IsStaff()
    view = MagicMock()

    staff_req = MagicMock(user=AuthenticatedUser(id=uuid.uuid4(), role="staff"))
    passenger_req = MagicMock(user=AuthenticatedUser(id=uuid.uuid4(), role="passenger"))

    assert permission.has_permission(staff_req, view) is True
    assert permission.has_permission(passenger_req, view) is False
    assert permission.has_permission(MagicMock(user=AuthenticatedValidatorDevice()), view) is False
    assert permission.has_permission(MagicMock(user=None), view) is False


@pytest.mark.unit
@pytest.mark.req("NFR-053")
def test_is_validator_device_allows_only_validator_role() -> None:
    """Verify IsValidatorDevice grants access solely to validator devices."""
    permission = IsValidatorDevice()
    view = MagicMock()

    assert permission.has_permission(MagicMock(user=AuthenticatedValidatorDevice()), view) is True
    assert permission.has_permission(MagicMock(user=AuthenticatedUser(id=uuid.uuid4(), role="staff")), view) is False
    assert permission.has_permission(MagicMock(user=None), view) is False
