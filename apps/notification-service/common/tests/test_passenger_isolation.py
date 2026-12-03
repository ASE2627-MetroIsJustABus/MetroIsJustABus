"""Cross-account passenger isolation tests for subscriptions, preferences, and inbox (FR-102, MET-79)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient

from common.permissions import IsPassenger
from inbox.models import InboxNotification
from inbox.services import create_inbox_notification
from preferences.models import NotificationChannel, NotificationPreference, PreferenceHistory
from preferences.services import set_preference
from subscriptions.models import EntityType, Subscription
from subscriptions.services import create_subscription

SUBSCRIPTIONS_URL = "/api/notifications/v1/subscriptions"
PREFERENCES_URL = "/api/notifications/v1/preferences"
INBOX_URL = "/api/notifications/v1/inbox"
INBOX_READ_ALL_URL = "/api/notifications/v1/inbox/read-all"


@dataclass(frozen=True)
class PassengerAResources:
    """Private notification resources owned by passenger A."""

    passenger_id: uuid.UUID
    subscription: Subscription
    preference: NotificationPreference
    notification: InboxNotification


def _iter_url_routes(patterns: list[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Recursively yield `(route_pattern, callback)` pairs for all Django URL patterns."""
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _iter_url_routes(entry.url_patterns, f"{prefix}{entry.pattern}")
        elif isinstance(entry, URLPattern):
            yield f"{prefix}{entry.pattern}", entry.callback


def _iter_private_notification_routes() -> Iterator[tuple[str, type[Any]]]:
    """Yield `(route_pattern, view_class)` for every passenger-private notification route."""
    private_prefixes = (
        "api/notifications/v1/subscriptions",
        "api/notifications/v1/preferences",
        "api/notifications/v1/inbox",
    )
    for route, callback in _iter_url_routes(get_resolver().url_patterns):
        if route.startswith(private_prefixes):
            yield route, getattr(callback, "view_class", None)


def _seed_passenger_a_resources(passenger_a: uuid.UUID) -> PassengerAResources:
    """Create one subscription, preference, and unread inbox notification for passenger A."""
    subscription = create_subscription(
        passenger_id=passenger_a,
        entity_type=EntityType.LINE,
        entity_id="L-ISOLATION",
    )
    preference = set_preference(
        passenger_id=passenger_a,
        channel=NotificationChannel.EMAIL,
        enabled=False,
        enabled_change_types=["DISRUPTION"],
    )
    notification, _ = create_inbox_notification(
        passenger_id=passenger_a,
        event_id=uuid.uuid4(),
        title="Private Alert A",
        body="Only passenger A may read or update this notification.",
        change_type="DISRUPTION",
        entity_type=EntityType.LINE,
        entity_id="L-ISOLATION",
    )
    return PassengerAResources(
        passenger_id=passenger_a,
        subscription=subscription,
        preference=preference,
        notification=notification,
    )


def _assert_non_passenger_denied(
    visitor: APIClient,
    staff: APIClient,
    *,
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
) -> None:
    """Assert that unauthenticated visitors (401) and staff users (403) are rejected."""
    visitor_resp = getattr(visitor, method)(url, payload, format="json")
    assert visitor_resp.status_code == 401
    assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

    staff_resp = getattr(staff, method)(url, payload, format="json")
    assert staff_resp.status_code == 403
    assert staff_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.unit
@pytest.mark.req("FR-102")
def test_all_private_notification_routes_declare_is_passenger_permission() -> None:
    """Ensure every subscription, preference, and inbox route enforces `IsPassenger`."""
    routes = list(_iter_private_notification_routes())
    expected = {
        "api/notifications/v1/subscriptions",
        "api/notifications/v1/subscriptions/<uuid:pk>",
        "api/notifications/v1/preferences",
        "api/notifications/v1/preferences/<str:channel>",
        "api/notifications/v1/inbox",
        "api/notifications/v1/inbox/read-all",
        "api/notifications/v1/inbox/<uuid:pk>/read",
    }
    assert {route for route, _ in routes} == expected

    for route, view_class in routes:
        assert view_class is not None
        assert list(getattr(view_class, "permission_classes", [])) == [IsPassenger], (
            f"Route {route} must enforce IsPassenger."
        )


@pytest.mark.django_db
@pytest.mark.req("FR-102")
@pytest.mark.req("NFR-050")
def test_non_passengers_denied_across_all_private_notification_endpoints(
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    """Verify visitors and staff are denied on every private notification endpoint and method."""
    visitor = APIClient()
    staff = staff_client(uuid.uuid4())
    sample_id = uuid.uuid4()

    checks: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", SUBSCRIPTIONS_URL, None),
        ("post", SUBSCRIPTIONS_URL, {"entityType": "LINE", "entityId": "L1"}),
        ("patch", f"{SUBSCRIPTIONS_URL}/{sample_id}", {"active": False}),
        ("delete", f"{SUBSCRIPTIONS_URL}/{sample_id}", None),
        ("get", PREFERENCES_URL, None),
        ("put", PREFERENCES_URL, {"preferences": []}),
        ("put", f"{PREFERENCES_URL}/EMAIL", {"enabled": False, "enabledChangeTypes": []}),
        ("patch", f"{PREFERENCES_URL}/EMAIL", {"enabled": False, "enabledChangeTypes": []}),
        ("get", INBOX_URL, None),
        ("post", f"{INBOX_URL}/{sample_id}/read", None),
        ("patch", f"{INBOX_URL}/{sample_id}/read", None),
        ("post", INBOX_READ_ALL_URL, None),
    ]
    for method, url, payload in checks:
        _assert_non_passenger_denied(visitor, staff, method=method, url=url, payload=payload)


@pytest.mark.django_db
@pytest.mark.req("FR-102")
def test_two_passengers_cross_account_subscription_isolation(
    passenger_client: Callable[[uuid.UUID], APIClient],
) -> None:
    """Verify passenger B cannot list, spoof ownership of, update, or cancel passenger A's subscriptions."""
    passenger_a = uuid.uuid4()
    passenger_b = uuid.uuid4()
    resources = _seed_passenger_a_resources(passenger_a)
    client_b = passenger_client(passenger_b)

    list_resp = client_b.get(f"{SUBSCRIPTIONS_URL}?passengerId={passenger_a}")
    assert list_resp.status_code == 200
    assert list_resp.json()["items"] == []

    patch_resp = client_b.patch(
        f"{SUBSCRIPTIONS_URL}/{resources.subscription.id}",
        {"active": False},
        format="json",
    )
    assert patch_resp.status_code == 404
    assert patch_resp.json()["error"]["code"] == "SUBSCRIPTION_NOT_FOUND"

    delete_resp = client_b.delete(f"{SUBSCRIPTIONS_URL}/{resources.subscription.id}")
    assert delete_resp.status_code == 404
    assert delete_resp.json()["error"]["code"] == "SUBSCRIPTION_NOT_FOUND"

    spoof_create = client_b.post(
        SUBSCRIPTIONS_URL,
        {"passengerId": str(passenger_a), "entityType": "LINE", "entityId": "L-ISOLATION"},
        format="json",
    )
    assert spoof_create.status_code == 201
    created_sub = Subscription.objects.get(id=spoof_create.json()["id"])
    assert created_sub.passenger_id == passenger_b

    resources.subscription.refresh_from_db()
    assert resources.subscription.active is True
    assert resources.subscription.cancelled_at is None


@pytest.mark.django_db
@pytest.mark.req("FR-102")
def test_two_passengers_cross_account_preference_isolation(
    passenger_client: Callable[[uuid.UUID], APIClient],
) -> None:
    """Verify passenger B cannot read or overwrite passenger A's notification preferences."""
    passenger_a = uuid.uuid4()
    passenger_b = uuid.uuid4()
    _seed_passenger_a_resources(passenger_a)
    client_a = passenger_client(passenger_a)
    client_b = passenger_client(passenger_b)

    history_count_a_before = PreferenceHistory.objects.filter(passenger_id=passenger_a).count()

    # Spoofed passengerId query param still returns passenger B's own defaults.
    get_b = client_b.get(f"{PREFERENCES_URL}?passengerId={passenger_a}")
    assert get_b.status_code == 200
    prefs_b = {item["channel"]: item for item in get_b.json()["preferences"]}
    assert prefs_b["EMAIL"]["enabled"] is True

    # Spoofed passengerId in bulk and single-channel updates only mutates passenger B.
    bulk_resp = client_b.put(
        PREFERENCES_URL,
        {
            "passengerId": str(passenger_a),
            "preferences": [
                {
                    "passengerId": str(passenger_a),
                    "channel": "IN_APP",
                    "enabled": False,
                    "enabledChangeTypes": [],
                }
            ],
        },
        format="json",
    )
    assert bulk_resp.status_code == 200

    for method in ("put", "patch"):
        detail_resp = getattr(client_b, method)(
            f"{PREFERENCES_URL}/EMAIL?passengerId={passenger_a}",
            {"passengerId": str(passenger_a), "enabled": True, "enabledChangeTypes": ["DELAY"]},
            format="json",
        )
        assert detail_resp.status_code == 200

    get_a = client_a.get(PREFERENCES_URL)
    assert get_a.status_code == 200
    prefs_a = {item["channel"]: item for item in get_a.json()["preferences"]}
    assert prefs_a["EMAIL"]["enabled"] is False
    assert prefs_a["EMAIL"]["enabledChangeTypes"] == ["DISRUPTION"]
    assert prefs_a["IN_APP"]["enabled"] is True
    assert PreferenceHistory.objects.filter(passenger_id=passenger_a).count() == history_count_a_before


@pytest.mark.django_db
@pytest.mark.req("FR-102")
def test_two_passengers_cross_account_notification_inbox_isolation(
    passenger_client: Callable[[uuid.UUID], APIClient],
) -> None:
    """Verify passenger B cannot read or mark passenger A's inbox notifications as read."""
    passenger_a = uuid.uuid4()
    passenger_b = uuid.uuid4()
    resources = _seed_passenger_a_resources(passenger_a)
    notif_b, _ = create_inbox_notification(
        passenger_id=passenger_b,
        event_id=uuid.uuid4(),
        title="Private Alert B",
        body="Owned by passenger B.",
        change_type="DELAY",
    )
    client_b = passenger_client(passenger_b)

    inbox_b = client_b.get(f"{INBOX_URL}?passengerId={passenger_a}")
    assert inbox_b.status_code == 200
    assert [item["id"] for item in inbox_b.json()["items"]] == [str(notif_b.id)]
    assert inbox_b.json()["unreadCount"] == 1

    for method in ("post", "patch"):
        deny_read = getattr(client_b, method)(f"{INBOX_URL}/{resources.notification.id}/read")
        assert deny_read.status_code == 404
        assert deny_read.json()["error"]["code"] == "NOTIFICATION_NOT_FOUND"

    read_all_b = client_b.post(f"{INBOX_READ_ALL_URL}?passengerId={passenger_a}")
    assert read_all_b.status_code == 200
    assert read_all_b.json()["markedCount"] == 1

    resources.notification.refresh_from_db()
    notif_b.refresh_from_db()
    assert resources.notification.read_at is None
    assert notif_b.read_at is not None
