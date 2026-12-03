from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework.permissions import BasePermission
from rest_framework.request import Request

if TYPE_CHECKING:
    from rest_framework.views import APIView

PASSENGER = "passenger"
VALIDATOR_DEVICE = "validator"


class DenyAll(BasePermission):
    """Default permission: every view must declare its own on purpose."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        return False


class IsPassenger(BasePermission):
    """Allow only authenticated human passengers."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and getattr(user, "role", None) == PASSENGER)


class IsValidatorDevice(BasePermission):
    """Allow only authenticated fixed validator devices or simulators (A-05, NFR-053)."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and getattr(user, "role", None) == VALIDATOR_DEVICE)
