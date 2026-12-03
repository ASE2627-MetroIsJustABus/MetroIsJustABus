import uuid
from unittest.mock import MagicMock

import pytest

from common.auth import AuthenticatedUser, AuthenticatedValidatorDevice
from common.permissions import DenyAll, IsPassenger, IsStaff, IsValidatorDevice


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
