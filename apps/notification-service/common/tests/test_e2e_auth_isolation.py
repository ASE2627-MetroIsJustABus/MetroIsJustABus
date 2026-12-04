"""E2E-07 role authorisation and two-passenger isolation tests for notification-service (MET-184)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from rest_framework.test import APIClient

from inbox.models import InboxNotification
from inbox.services import create_inbox_notification
from preferences.models import NotificationChannel, PreferenceHistory
from preferences.services import set_preference
from subscriptions.models import EntityType, Subscription
from subscriptions.services import create_subscription

pytestmark = [pytest.mark.django_db]

SUBSCRIPTIONS_URL = "/api/notifications/v1/subscriptions"
PREFERENCES_URL = "/api/notifications/v1/preferences"
INBOX_URL = "/api/notifications/v1/inbox"
INBOX_READ_ALL_URL = "/api/notifications/v1/inbox/read-all"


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
    """Assert denial status, error code, and that protected content is never disclosed."""
    resp = getattr(client, method)(url, payload, format="json")
    assert resp.status_code == status_code
    assert resp.json()["error"]["code"] == error_code
    if forbidden_text:
        assert forbidden_text not in resp.content.decode("utf-8")


@pytest.mark.req("E2E-07", "FR-100", "FR-101", "FR-102", "NFR-050")
def test_e2e_07_notification_roles_and_two_passenger_isolation(
    passenger_client: Callable[[uuid.UUID], APIClient],
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    """Verify visitor/staff denial and two-passenger isolation for subscriptions, preferences, and notifications."""
    passenger_a = uuid.uuid4()
    passenger_b = uuid.uuid4()
    client_a = passenger_client(passenger_a)
    client_b = passenger_client(passenger_b)
    visitor = APIClient()
    staff = staff_client(uuid.uuid4())

    sub_a = create_subscription(passenger_id=passenger_a, entity_type=EntityType.LINE, entity_id="L-E2E07")
    set_preference(
        passenger_id=passenger_a,
        channel=NotificationChannel.EMAIL,
        enabled=False,
        enabled_change_types=["DISRUPTION"],
    )
    notif_a, _ = create_inbox_notification(
        passenger_id=passenger_a,
        event_id=uuid.uuid4(),
        title="Private Alert E2E07",
        body="Confidential notification body for passenger A",
        change_type="DISRUPTION",
        entity_type=EntityType.LINE,
        entity_id="L-E2E07",
    )
    pref_history_before = PreferenceHistory.objects.filter(passenger_id=passenger_a).count()

    # 1. Passenger A can access their own resources.
    assert len(client_a.get(SUBSCRIPTIONS_URL).json()["items"]) == 1
    assert client_a.get(PREFERENCES_URL).status_code == 200
    assert len(client_a.get(INBOX_URL).json()["items"]) == 1

    # 2. Visitor (401) and staff (403) are rejected on private passenger endpoints.
    for method, url, payload in [
        ("get", SUBSCRIPTIONS_URL, None),
        ("patch", f"{SUBSCRIPTIONS_URL}/{sub_a.id}", {"active": False}),
        ("delete", f"{SUBSCRIPTIONS_URL}/{sub_a.id}", None),
        ("get", PREFERENCES_URL, None),
        ("put", f"{PREFERENCES_URL}/EMAIL", {"enabled": True, "enabledChangeTypes": []}),
        ("get", INBOX_URL, None),
        ("post", f"{INBOX_URL}/{notif_a.id}/read", None),
    ]:
        _assert_denied(
            visitor,
            method=method,
            url=url,
            status_code=401,
            error_code="NOT_AUTHENTICATED",
            payload=payload,
            forbidden_text="Confidential notification body",
        )
        _assert_denied(
            staff,
            method=method,
            url=url,
            status_code=403,
            error_code="PERMISSION_DENIED",
            payload=payload,
            forbidden_text="Confidential notification body",
        )

    # 3. Passenger B alters resource IDs and passengerId params across all three resource types.
    assert client_b.get(f"{SUBSCRIPTIONS_URL}?passengerId={passenger_a}").json()["items"] == []
    _assert_denied(
        client_b,
        method="patch",
        url=f"{SUBSCRIPTIONS_URL}/{sub_a.id}",
        status_code=404,
        error_code="SUBSCRIPTION_NOT_FOUND",
        payload={"active": False},
    )
    _assert_denied(
        client_b,
        method="delete",
        url=f"{SUBSCRIPTIONS_URL}/{sub_a.id}",
        status_code=404,
        error_code="SUBSCRIPTION_NOT_FOUND",
    )

    # Spoofed passengerId on preference update only affects passenger B, never passenger A.
    pref_b_resp = client_b.put(
        f"{PREFERENCES_URL}/EMAIL?passengerId={passenger_a}",
        {"passengerId": str(passenger_a), "enabled": True, "enabledChangeTypes": ["DELAY"]},
        format="json",
    )
    assert pref_b_resp.status_code == 200

    # Notification inbox isolation: B sees empty inbox and cannot mark A's notification read.
    inbox_b = client_b.get(f"{INBOX_URL}?passengerId={passenger_a}")
    assert inbox_b.status_code == 200
    assert inbox_b.json()["items"] == []
    assert "Confidential notification body" not in inbox_b.content.decode("utf-8")

    _assert_denied(
        client_b,
        method="post",
        url=f"{INBOX_URL}/{notif_a.id}/read",
        status_code=404,
        error_code="NOTIFICATION_NOT_FOUND",
        forbidden_text="Confidential notification body",
    )
    assert client_b.post(f"{INBOX_READ_ALL_URL}?passengerId={passenger_a}").json()["markedCount"] == 0

    # 4. Passenger A's state remains completely intact.
    sub_a.refresh_from_db()
    notif_a.refresh_from_db()
    assert Subscription.objects.get(id=sub_a.id).active is True
    assert sub_a.cancelled_at is None
    assert InboxNotification.objects.get(id=notif_a.id).read_at is None
    assert PreferenceHistory.objects.filter(passenger_id=passenger_a).count() == pref_history_before
    prefs_a = {item["channel"]: item for item in client_a.get(PREFERENCES_URL).json()["preferences"]}
    assert prefs_a["EMAIL"]["enabled"] is False
    assert prefs_a["EMAIL"]["enabledChangeTypes"] == ["DISRUPTION"]
