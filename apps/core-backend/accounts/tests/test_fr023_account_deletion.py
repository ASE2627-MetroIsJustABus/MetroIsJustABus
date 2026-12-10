"""FR-023 / NFR-056 / A-09: a passenger deletes their own account; access ends, profile and contact data go, the id
stays as the reference for retained history, and one PassengerAccountDeleted v1 event without PII is enqueued."""

import json

import pytest
from rest_framework.test import APIClient

from accounts.models import AccountProfile, AuthSession, RoleAssignment, User
from accounts.services import create_user_credentials
from outbox.models import OutboxEvent

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-023"), pytest.mark.req("NFR-056")]
URL = "/api/core/v1/me/account"
PASSWORD = "pass-aaaa-1111"


def _login(email: str, password: str = PASSWORD) -> APIClient:
    client = APIClient()
    response = client.post("/api/core/v1/auth/login", {"email": email, "password": password}, format="json")
    assert response.status_code == 200, response.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return client


def _passenger(email: str, *, role: str = RoleAssignment.Role.PASSENGER) -> tuple[User, APIClient]:
    user = create_user_credentials(email=email, raw_password=PASSWORD, full_name="Alice Silva", role=role)
    AccountProfile.objects.filter(user=user).update(phone="+351 912 345 678")
    return user, _login(email)


def test_a_passenger_deletes_their_account_and_access_ends() -> None:
    user, client = _passenger("alice@example.com")
    second_device = _login("alice@example.com")

    response = client.delete(URL, {"password": PASSWORD}, format="json")

    assert response.status_code == 204
    # Every session is revoked: both tokens stop working at once.
    assert client.get("/api/core/v1/me/profile").status_code == 401
    assert second_device.get("/api/core/v1/auth/session").status_code == 401
    assert not AuthSession.objects.filter(user=user, revoked_at__isnull=True).exists()
    # Login with the old credentials fails.
    login = APIClient().post(
        "/api/core/v1/auth/login", {"email": "alice@example.com", "password": PASSWORD}, format="json"
    )
    assert login.status_code == 401 and login.json()["error"]["code"] == "INVALID_CREDENTIALS"
    # A repeat call is not accepted.
    assert client.delete(URL, {"password": PASSWORD}, format="json").status_code == 401


def test_profile_and_contact_data_are_removed_and_the_id_is_kept_for_history() -> None:
    user, client = _passenger("alice@example.com")

    assert client.delete(URL, {"password": PASSWORD}, format="json").status_code == 204

    assert not AccountProfile.objects.filter(user_id=user.id).exists()  # full name, contact email, phone gone
    kept = User.objects.get(id=user.id)  # the reference that ticket and notification history holds stays valid
    assert kept.status == User.Status.DISABLED
    assert "alice" not in kept.email and kept.email.endswith(".invalid")
    assert not kept.check_password(PASSWORD)  # the old password hash is gone
    assert not RoleAssignment.objects.filter(user=user, active=True).exists()
    # The email is free again; a new registration is a different account with a different id.
    other = create_user_credentials(email="alice@example.com", raw_password=PASSWORD, full_name="Alice Two")
    assert other.id != user.id


def test_one_account_deleted_event_without_personal_data_is_enqueued() -> None:
    user, client = _passenger("alice@example.com")

    assert client.delete(URL, {"password": PASSWORD}, format="json").status_code == 204

    events = list(OutboxEvent.objects.filter(event_type="PassengerAccountDeleted"))
    assert len(events) == 1
    event = events[0]
    assert event.routing_key == "core.account.deleted"
    assert event.body["version"] == 1 and event.body["producer"] == "core-backend"
    assert set(event.body["payload"]) == {"passengerId", "deletedAt"}
    assert event.body["payload"]["passengerId"] == str(user.id)
    text = json.dumps(event.body)
    for personal in ("alice", "Alice", "Silva", "912 345"):
        assert personal not in text


@pytest.mark.parametrize("body", [{}, {"password": ""}])
def test_a_missing_password_is_a_validation_error_and_nothing_changes(body: dict[str, str]) -> None:
    user, client = _passenger("alice@example.com")
    response = client.delete(URL, body, format="json")
    assert response.status_code == 400 and response.json()["error"]["code"] == "VALIDATION_ERROR"
    _assert_untouched(user, client)


def test_a_wrong_password_is_refused_and_nothing_changes() -> None:
    user, client = _passenger("alice@example.com")
    response = client.delete(URL, {"password": "not-my-password"}, format="json")
    assert response.status_code == 401 and response.json()["error"]["code"] == "INVALID_CREDENTIALS"
    _assert_untouched(user, client)


def test_staff_and_visitors_cannot_use_the_route() -> None:
    staff, staff_client = _passenger("staff@example.com", role=RoleAssignment.Role.STAFF)
    assert staff_client.delete(URL, {"password": PASSWORD}, format="json").status_code == 403
    assert APIClient().delete(URL, {"password": PASSWORD}, format="json").status_code == 401
    assert User.objects.get(id=staff.id).status == User.Status.ACTIVE
    assert not OutboxEvent.objects.filter(event_type="PassengerAccountDeleted").exists()


def test_a_passenger_only_ever_deletes_their_own_account() -> None:
    alice, alice_client = _passenger("alice@example.com")
    bob, bob_client = _passenger("bob@example.com")
    # Bob's password does not work against Alice's account, and there is no id to aim at another account.
    assert alice_client.delete(URL, {"password": "pass-aaaa-1111-bob"}, format="json").status_code == 401
    assert alice_client.delete(f"{URL}/{bob.id}", {"password": PASSWORD}, format="json").status_code == 404

    assert alice_client.delete(URL, {"password": PASSWORD}, format="json").status_code == 204

    _assert_untouched(bob, bob_client)
    events = OutboxEvent.objects.filter(event_type="PassengerAccountDeleted")
    assert [e.body["payload"]["passengerId"] for e in events] == [str(alice.id)]


def _assert_untouched(user: User, client: APIClient) -> None:
    fresh = User.objects.get(id=user.id)
    assert fresh.status == User.Status.ACTIVE and fresh.check_password(PASSWORD)
    assert AccountProfile.objects.filter(user_id=user.id).exists()
    assert client.get("/api/core/v1/auth/session").status_code == 200
