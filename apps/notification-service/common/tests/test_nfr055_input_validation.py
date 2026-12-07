"""NFR-055: server-side validation of malformed and unauthorised input on notification-service write endpoints.

Every rejection must use the single error shape (conventions.md, API) and expose no internals (NFR-063).
"""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.test import Client
from rest_framework.test import APIClient

from inbox.models import InboxNotification
from inbox.services import create_inbox_notification
from preferences.models import NotificationPreference
from subscriptions.models import EntityType, Subscription
from subscriptions.services import create_subscription

SUBSCRIPTIONS = "/api/notifications/v1/subscriptions"
PREFERENCES = "/api/notifications/v1/preferences"
INBOX = "/api/notifications/v1/inbox"

SQL_PAYLOAD = "line'); DROP TABLE subscriptions;--"
SCRIPT_PAYLOAD = '<script>alert("x")</script>'
INTERNAL_MARKERS = ("Traceback", 'File "', "django.", "psycopg", "sqlite", "IntegrityError", "KeyError", "SELECT ")

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-055")]

ClientFactory = Callable[[uuid.UUID], APIClient]


def assert_error(response: Any, status: int, code: str) -> None:
    """Standard error shape, the expected code, and no stack trace or internals in the body."""
    assert response.status_code == status, response.content
    assert response["Content-Type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "correlationId"}
    assert body["error"]["code"] == code
    text = response.content.decode("utf-8")
    for marker in INTERNAL_MARKERS:
        assert marker not in text


# --- authentication and role ---

PASSENGER_WRITES = [
    ("post", SUBSCRIPTIONS, {"entityType": "LINE", "entityId": "L1"}),
    ("put", PREFERENCES, {"preferences": [{"channel": "IN_APP", "enabled": True}]}),
    ("put", f"{PREFERENCES}/IN_APP", {"enabled": True}),
    ("post", f"{INBOX}/read-all", None),
]


@pytest.mark.parametrize(("method", "url", "payload"), PASSENGER_WRITES, ids=["sub", "prefs", "pref", "read-all"])
def test_passenger_writes_require_a_token(method: str, url: str, payload: dict[str, Any] | None) -> None:
    assert_error(getattr(APIClient(), method)(url, payload, format="json"), 401, "NOT_AUTHENTICATED")


@pytest.mark.parametrize(("method", "url", "payload"), PASSENGER_WRITES, ids=["sub", "prefs", "pref", "read-all"])
def test_passenger_writes_reject_a_forged_token(method: str, url: str, payload: dict[str, Any] | None) -> None:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer eyJhbGciOiJub25lIn0.eyJyb2xlIjoicGFzc2VuZ2VyIn0.")  # gitleaks:allow
    assert_error(getattr(client, method)(url, payload, format="json"), 401, "NOT_AUTHENTICATED")


@pytest.mark.parametrize(("method", "url", "payload"), PASSENGER_WRITES, ids=["sub", "prefs", "pref", "read-all"])
def test_passenger_writes_reject_the_staff_role(
    staff_client: ClientFactory, method: str, url: str, payload: dict[str, Any] | None
) -> None:
    response = getattr(staff_client(uuid.uuid4()), method)(url, payload, format="json")
    assert_error(response, 403, "PERMISSION_DENIED")
    assert not Subscription.objects.exists()


# --- another passenger's resources ---


def test_another_passengers_subscription_is_not_found(passenger_client: ClientFactory) -> None:
    owner = uuid.uuid4()
    subscription = create_subscription(passenger_id=owner, entity_type=EntityType.LINE, entity_id="L1")
    intruder = passenger_client(uuid.uuid4())

    assert_error(
        intruder.patch(f"{SUBSCRIPTIONS}/{subscription.id}", {"active": False}, format="json"),
        404,
        "SUBSCRIPTION_NOT_FOUND",
    )
    assert_error(intruder.delete(f"{SUBSCRIPTIONS}/{subscription.id}"), 404, "SUBSCRIPTION_NOT_FOUND")
    subscription.refresh_from_db()
    assert subscription.active is True


def test_another_passengers_notification_cannot_be_marked_read(passenger_client: ClientFactory) -> None:
    owner = uuid.uuid4()
    notification, _created = create_inbox_notification(
        passenger_id=owner,
        event_id=uuid.uuid4(),
        title="Delay",
        body="Delay on L1",
        change_type="DISRUPTION",
        entity_type="LINE",
        entity_id="L1",
    )

    response = passenger_client(uuid.uuid4()).post(f"{INBOX}/{notification.id}/read")

    assert_error(response, 404, "NOTIFICATION_NOT_FOUND")
    notification.refresh_from_db()
    assert notification.read_at is None


# --- subscriptions: malformed bodies ---


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        pytest.param({}, "VALIDATION_ERROR", id="missing-fields"),
        pytest.param({"entityType": "PLANET", "entityId": "L1"}, "VALIDATION_ERROR", id="type-not-a-choice"),
        pytest.param({"entityType": ["LINE"], "entityId": "L1"}, "VALIDATION_ERROR", id="type-list"),
        pytest.param({"entityType": "LINE", "entityId": {"id": 1}}, "VALIDATION_ERROR", id="id-object"),
        pytest.param({"entityType": "LINE", "entityId": ""}, "VALIDATION_ERROR", id="id-empty"),
        pytest.param({"entityType": "LINE", "entityId": "x" * 129}, "VALIDATION_ERROR", id="id-over-long"),
    ],
)
def test_subscription_create_rejects_malformed_bodies(
    passenger_client: ClientFactory, payload: dict[str, Any], code: str
) -> None:
    response = passenger_client(uuid.uuid4()).post(SUBSCRIPTIONS, payload, format="json")
    assert_error(response, 400, code)
    assert not Subscription.objects.exists()


@pytest.mark.parametrize("entity_id", [SQL_PAYLOAD, SCRIPT_PAYLOAD], ids=["sql", "script"])
def test_subscription_create_stores_text_as_data_and_ignores_owner_from_body(
    passenger_client: ClientFactory, entity_id: str
) -> None:
    passenger_id = uuid.uuid4()
    body = {"entityType": "LINE", "entityId": entity_id, "passengerId": str(uuid.uuid4()), "active": False}

    response = passenger_client(passenger_id).post(SUBSCRIPTIONS, body, format="json")

    assert response.status_code == 201
    subscription = Subscription.objects.get()
    assert subscription.entity_id == entity_id
    assert subscription.passenger_id == passenger_id
    assert subscription.active is True


def test_subscription_update_rejects_a_non_boolean(passenger_client: ClientFactory) -> None:
    owner = uuid.uuid4()
    subscription = create_subscription(passenger_id=owner, entity_type=EntityType.LINE, entity_id="L1")
    response = passenger_client(owner).patch(f"{SUBSCRIPTIONS}/{subscription.id}", {"active": "maybe"}, format="json")
    assert_error(response, 400, "VALIDATION_ERROR")


def test_unparseable_json_is_a_malformed_request(make_token: Callable[[uuid.UUID, str], str]) -> None:
    token = make_token(uuid.uuid4(), "passenger")
    response = Client().post(
        SUBSCRIPTIONS, data='{"entityType": ', content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}"
    )
    assert_error(response, 400, "MALFORMED_REQUEST")


# --- preferences: malformed bodies ---


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        pytest.param({}, "VALIDATION_ERROR", id="missing-preferences"),
        pytest.param({"preferences": "IN_APP"}, "VALIDATION_ERROR", id="preferences-not-a-list"),
        pytest.param({"preferences": [{"enabled": True}]}, "VALIDATION_ERROR", id="item-missing-channel"),
        pytest.param({"preferences": [{"channel": "IN_APP"}]}, "VALIDATION_ERROR", id="item-missing-enabled"),
        pytest.param(
            {"preferences": [{"channel": "IN_APP", "enabled": "maybe"}]}, "VALIDATION_ERROR", id="item-enabled-not-bool"
        ),
        pytest.param(
            {"preferences": [{"channel": "SMS", "enabled": True}]}, "VALIDATION_ERROR", id="item-unknown-channel"
        ),
        pytest.param(
            {"preferences": [{"channel": "IN_APP", "enabled": True, "enabledChangeTypes": ["EVERYTHING"]}]},
            "VALIDATION_ERROR",
            id="item-unknown-change-type",
        ),
    ],
)
def test_bulk_preferences_reject_malformed_bodies(
    passenger_client: ClientFactory, payload: dict[str, Any], code: str
) -> None:
    response = passenger_client(uuid.uuid4()).put(PREFERENCES, payload, format="json")
    assert_error(response, 400, code)
    assert not NotificationPreference.objects.exists()


@pytest.mark.parametrize(
    ("channel", "payload", "code"),
    [
        pytest.param("IN_APP", {}, "VALIDATION_ERROR", id="missing-enabled"),
        pytest.param("IN_APP", {"enabled": [True]}, "VALIDATION_ERROR", id="enabled-list"),
        pytest.param(
            "IN_APP", {"enabled": True, "enabledChangeTypes": "DISRUPTION"}, "VALIDATION_ERROR", id="types-not-a-list"
        ),
        pytest.param("SMS", {"enabled": True}, "INVALID_CHANNEL", id="unknown-channel"),
        pytest.param("IN_APP'--", {"enabled": True}, "INVALID_CHANNEL", id="sql-in-channel"),
    ],
)
def test_single_preference_rejects_malformed_input(
    passenger_client: ClientFactory, channel: str, payload: dict[str, Any], code: str
) -> None:
    response = passenger_client(uuid.uuid4()).put(f"{PREFERENCES}/{channel}", payload, format="json")
    assert_error(response, 400, code)
    assert not NotificationPreference.objects.exists()
    assert not InboxNotification.objects.exists()
