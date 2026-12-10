"""FR-022 / A-14: a passenger views their own profile and edits only the contact data (contactEmail, phone)."""

import pytest
from rest_framework.test import APIClient

from accounts.models import RoleAssignment, User
from accounts.services import create_user_credentials

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-022")]
URL = "/api/core/v1/me/profile"
PASSWORD = "pass-aaaa-1111"


def _signed_in(email: str, *, role: str = RoleAssignment.Role.PASSENGER, name: str = "Alice Silva") -> APIClient:
    create_user_credentials(email=email, raw_password=PASSWORD, full_name=name, role=role)
    client = APIClient()
    token = client.post("/api/core/v1/auth/login", {"email": email, "password": PASSWORD}, format="json").json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token['accessToken']}")
    return client


def test_a_passenger_views_their_own_profile() -> None:
    body = _signed_in("alice@example.com").get(URL).json()
    user = User.objects.get(email="alice@example.com")
    assert body == {"id": str(user.id), "email": "alice@example.com", "fullName": "Alice Silva",
                    "contactEmail": "alice@example.com", "phone": ""}  # fmt: skip


def test_a_passenger_updates_contact_email_and_phone() -> None:
    client = _signed_in("alice@example.com")
    response = client.patch(URL, {"contactEmail": "Alerts@Example.com", "phone": "+351 912 345-678"}, format="json")
    assert response.status_code == 200
    assert response.json()["contactEmail"] == "Alerts@Example.com" and response.json()["phone"] == "+351 912 345-678"
    profile = User.objects.get(email="alice@example.com").profile
    assert (profile.contact_email, profile.phone) == ("Alerts@Example.com", "+351 912 345-678")
    # Login identity unchanged: the old credentials still work and the email stays the login.
    assert client.get(URL).json()["email"] == "alice@example.com"
    assert client.patch(URL, {"phone": ""}, format="json").json()["phone"] == ""  # phone may be cleared


@pytest.mark.parametrize(
    "body",
    [
        {"contactEmail": "not-an-email"},
        {"contactEmail": ""},
        {"phone": "call me maybe"},
        {"phone": "1" * 33},
        {},
    ],
)
def test_invalid_contact_values_are_rejected(body: dict[str, str]) -> None:
    client = _signed_in("alice@example.com")
    response = client.patch(URL, body, format="json")
    assert response.status_code == 400 and response.json()["error"]["code"] == "VALIDATION_ERROR"
    profile = User.objects.get(email="alice@example.com").profile
    assert (profile.contact_email, profile.phone) == ("alice@example.com", "")


@pytest.mark.parametrize(
    "field,value",
    [
        ("email", "mallory@example.com"),
        ("fullName", "Mallory"),
        ("id", "0f1e2d3c-4b5a-4968-8776-655443322110"),
        ("role", "staff"),
        ("status", "DISABLED"),
        ("nickname", "x"),
    ],  # fmt: skip
)
def test_protected_or_unknown_fields_are_rejected_and_nothing_changes(field: str, value: str) -> None:
    client = _signed_in("alice@example.com")
    response = client.patch(URL, {"contactEmail": "new@example.com", field: value}, format="json")
    assert response.status_code == 400 and response.json()["error"]["code"] == "VALIDATION_ERROR"
    user = User.objects.get(email="alice@example.com")
    assert user.status == User.Status.ACTIVE
    assert (user.profile.full_name, user.profile.contact_email) == ("Alice Silva", "alice@example.com")
    assert list(user.role_assignments.values_list("role", flat=True)) == [RoleAssignment.Role.PASSENGER]


def test_a_passenger_sees_and_changes_only_their_own_profile() -> None:
    alice = _signed_in("alice@example.com")
    _signed_in("bob@example.com", name="Bob Costa")
    assert alice.get(URL).json()["email"] == "alice@example.com"
    alice.patch(URL, {"phone": "123"}, format="json")
    assert User.objects.get(email="bob@example.com").profile.phone == ""


def test_visitor_401_and_staff_403() -> None:
    visitor = APIClient()
    assert visitor.get(URL).status_code == 401
    assert visitor.patch(URL, {"phone": "1"}, format="json").status_code == 401
    staff = _signed_in("staff@example.com", role=RoleAssignment.Role.STAFF, name="Staff User")
    assert staff.get(URL).status_code == 403
    assert staff.patch(URL, {"phone": "1"}, format="json").status_code == 403
