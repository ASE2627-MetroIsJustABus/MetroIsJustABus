"""NFR-056 / FR-023 / A-09: PassengerAccountDeleted v1 ends what notification-service holds for the passenger, keeps
the history, and suppresses every later delivery to that passenger, including delayed and replayed events."""

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from metro_common.events import DisruptionCreatedV1, PassengerAccountDeletedV1, build_core_event_envelope
from rest_framework.test import APIClient

from inbox.models import InboxEvent, InboxNotification
from notifications.events.account_deleted import VALIDATOR
from notifications.events.handler import handle_event_message
from notifications.models import DeletedPassenger, NotificationRecord
from notifications.tests.test_ticket_purchased import purchase_event
from preferences.models import ChangeType, NotificationChannel, NotificationPreference, PreferenceHistory
from preferences.services import set_preference
from subscriptions.models import EntityType, Subscription, SubscriptionHistory
from subscriptions.services import create_subscription

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-056"), pytest.mark.req("FR-023")]
LINE = str(uuid.uuid4())


def _subscriber() -> uuid.UUID:
    passenger_id = uuid.uuid4()
    create_subscription(passenger_id, EntityType.LINE, LINE)
    set_preference(passenger_id, NotificationChannel.IN_APP, True, [ChangeType.DISRUPTION])
    return passenger_id


def _deleted(passenger_id: uuid.UUID, deleted_at: datetime) -> dict[str, Any]:
    payload = PassengerAccountDeletedV1(passenger_id=passenger_id, deleted_at=deleted_at)
    return build_core_event_envelope(
        payload, event_key=f"{payload.TYPE}:{passenger_id}", occurred_at=deleted_at, correlation_id="nfr056-test"
    ).model_dump(mode="json", by_alias=True)


def _disruption(occurred_at: datetime) -> dict[str, Any]:
    payload = DisruptionCreatedV1(
        disruption_id=uuid.uuid4(), disruption_type="DELAY", action="CREATED", status="ACTIVE", version=1,
        title="Signal fault", description="Delays expected", delay_minutes=10, effective_from=occurred_at,
        effective_to=occurred_at + timedelta(hours=1), source="STAFF", entity_type="LINE", entity_id=LINE,
        line_id=LINE,
    )  # fmt: skip
    return build_core_event_envelope(
        payload, event_key=f"nfr056:{uuid.uuid4()}", occurred_at=occurred_at, correlation_id="nfr056-disruption"
    ).model_dump(mode="json", by_alias=True)


def test_runtime_validator_matches_committed_contract() -> None:
    schema_path = Path(__file__).resolve().parents[4] / "contracts/events/passenger-account-deleted.v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    for key in ("properties", "required", "$defs"):
        assert VALIDATOR.schema[key] == schema[key]


def test_deletion_ends_subscriptions_and_preferences_and_keeps_history() -> None:
    passenger = _subscriber()
    other = _subscriber()
    handle_event_message(_disruption(datetime.now(UTC)))  # one notification before the deletion
    records_before = NotificationRecord.objects.filter(passenger_id=passenger).count()
    assert records_before > 0
    deleted_at = datetime.now(UTC)

    ok, status, _ = handle_event_message(_deleted(passenger, deleted_at), routing_key="core.account.deleted")

    assert (ok, status) == (True, "processed")
    subscription = Subscription.objects.get(passenger_id=passenger)
    assert (subscription.active, subscription.cancelled_at) == (False, deleted_at)
    assert SubscriptionHistory.objects.get(passenger_id=passenger).valid_to == deleted_at  # kept, closed
    preference = NotificationPreference.objects.get(passenger_id=passenger, channel=NotificationChannel.IN_APP)
    assert (preference.enabled, preference.enabled_change_types) == (False, [])
    assert not PreferenceHistory.objects.filter(passenger_id=passenger, valid_to__isnull=True, enabled=True).exists()
    assert DeletedPassenger.objects.get(passenger_id=passenger).deleted_at == deleted_at
    # History kept per A-09: the earlier notification and its delivery record stay.
    assert InboxNotification.objects.filter(passenger_id=passenger).count() == 1
    assert NotificationRecord.objects.filter(passenger_id=passenger).count() == records_before
    # Another passenger is untouched.
    assert Subscription.objects.get(passenger_id=other).active
    assert not DeletedPassenger.objects.filter(passenger_id=other).exists()


def test_a_duplicate_deletion_event_changes_nothing() -> None:
    passenger = _subscriber()
    event = _deleted(passenger, datetime.now(UTC))
    assert handle_event_message(event)[1] == "processed"
    before = (SubscriptionHistory.objects.count(), PreferenceHistory.objects.count(), InboxEvent.objects.count())

    assert handle_event_message(event)[:2] == (True, "already_processed")

    assert (
        SubscriptionHistory.objects.count(),
        PreferenceHistory.objects.count(),
        InboxEvent.objects.count(),
    ) == before
    assert DeletedPassenger.objects.filter(passenger_id=passenger).count() == 1


def test_a_delayed_change_event_from_before_the_deletion_is_not_delivered() -> None:
    passenger = _subscriber()
    still_here = _subscriber()
    disruption_time = datetime.now(UTC) + timedelta(seconds=1)  # the passenger was subscribed at this time
    handle_event_message(_deleted(passenger, disruption_time + timedelta(minutes=5)))

    ok, status, records = handle_event_message(_disruption(disruption_time))  # arrives late, after the deletion

    assert (ok, status) == (True, "processed")
    assert {r.passenger_id for r in records} == {still_here}
    assert not InboxNotification.objects.filter(passenger_id=passenger).exists()
    assert not NotificationRecord.objects.filter(passenger_id=passenger).exists()


def test_a_purchase_confirmation_after_the_deletion_is_not_delivered() -> None:
    passenger = uuid.uuid4()
    handle_event_message(_deleted(passenger, datetime.now(UTC)))
    event = purchase_event(passenger)

    ok, status, records = handle_event_message(event)

    assert (ok, status, records) == (True, "suppressed_deleted_passenger", [])
    assert not InboxNotification.objects.filter(passenger_id=passenger).exists()
    assert InboxEvent.objects.filter(event_id=event["eventId"]).exists()  # acknowledged once, never redelivered
    assert handle_event_message(event)[1] == "already_processed"


def test_a_deletion_for_a_passenger_with_nothing_here_is_recorded() -> None:
    passenger = uuid.uuid4()
    assert handle_event_message(_deleted(passenger, datetime.now(UTC)))[1] == "processed"
    assert DeletedPassenger.objects.filter(passenger_id=passenger).exists()


def test_an_invalid_deletion_event_is_refused_and_not_acknowledged() -> None:
    event = _deleted(uuid.uuid4(), datetime.now(UTC))
    del event["payload"]["passengerId"]
    with pytest.raises(Exception):  # noqa: B017 - jsonschema ValidationError; the consumer dead-letters it
        handle_event_message(event)
    assert not InboxEvent.objects.filter(event_id=event["eventId"]).exists()


def test_a_deleted_passengers_unexpired_token_no_longer_works_here(make_token: Callable[[uuid.UUID, str], str]) -> None:
    """Core revokes the session at once; notification-service verifies tokens locally, so it refuses them too."""
    passenger = uuid.uuid4()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(passenger, 'passenger')}")
    assert client.get("/api/notifications/v1/inbox").status_code == 200
    handle_event_message(_deleted(passenger, datetime.now(UTC)))
    assert client.get("/api/notifications/v1/inbox").status_code == 401
