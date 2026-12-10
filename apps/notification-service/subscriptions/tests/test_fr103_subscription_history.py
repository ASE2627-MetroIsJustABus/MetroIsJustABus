"""FR-103: subscription periods and notifications survive cancellation and re-activation (A-09, MET-80)."""

import datetime
import uuid
from collections.abc import Callable

import pytest
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from notifications.services import RelevantChangeEvent, process_relevant_change
from preferences.models import ChangeType
from subscriptions.exceptions import SubscriptionAlreadyExists, SubscriptionNotFound
from subscriptions.models import EntityType, Subscription, SubscriptionHistory
from subscriptions.services import cancel_subscription, create_subscription, update_subscription_status

SUBSCRIPTIONS_URL = "/api/notifications/v1/subscriptions"

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-103")]


def _periods(subscription: Subscription) -> list[SubscriptionHistory]:
    return list(SubscriptionHistory.objects.filter(subscription=subscription).order_by("valid_from", "created_at"))


def test_create_cancel_reactivate_cancel_keeps_every_period() -> None:
    passenger_id = uuid.uuid4()
    sub = create_subscription(passenger_id=passenger_id, entity_type=EntityType.LINE, entity_id="L-BLUE")
    cancel_subscription(subscription_id=sub.id, passenger_id=passenger_id)
    again = create_subscription(passenger_id=passenger_id, entity_type=EntityType.LINE, entity_id="L-BLUE")
    cancel_subscription(subscription_id=sub.id, passenger_id=passenger_id)

    assert again.id == sub.id
    periods = _periods(sub)
    assert len(periods) == 2
    assert all(p.valid_to is not None and p.valid_to >= p.valid_from for p in periods)
    assert periods[0].valid_to <= periods[1].valid_from
    assert {(p.passenger_id, p.entity_type, p.entity_id) for p in periods} == {(passenger_id, "LINE", "L-BLUE")}


def test_reactivation_through_status_update_opens_a_new_period_and_closes_on_cancel() -> None:
    passenger_id = uuid.uuid4()
    sub = create_subscription(passenger_id=passenger_id, entity_type=EntityType.STOP, entity_id="S-1")
    update_subscription_status(subscription_id=sub.id, passenger_id=passenger_id, active=False)
    update_subscription_status(subscription_id=sub.id, passenger_id=passenger_id, active=True)

    periods = _periods(sub)
    assert len(periods) == 2
    assert periods[0].valid_to is not None
    assert periods[1].valid_to is None
    sub.refresh_from_db()
    assert sub.active is True and sub.cancelled_at is None


def test_open_period_matches_the_subscription_row_after_cancel() -> None:
    passenger_id = uuid.uuid4()
    sub = create_subscription(passenger_id=passenger_id, entity_type=EntityType.TRIP, entity_id="T-9")
    cancel_subscription(subscription_id=sub.id, passenger_id=passenger_id)

    sub.refresh_from_db()
    (period,) = _periods(sub)
    assert period.valid_to == sub.cancelled_at


def test_repeated_cancel_and_duplicate_create_add_no_period() -> None:
    passenger_id = uuid.uuid4()
    sub = create_subscription(passenger_id=passenger_id, entity_type=EntityType.LINE, entity_id="L-RED")
    with pytest.raises(SubscriptionAlreadyExists):
        create_subscription(passenger_id=passenger_id, entity_type=EntityType.LINE, entity_id="L-RED")
    cancel_subscription(subscription_id=sub.id, passenger_id=passenger_id)
    first_end = _periods(sub)[0].valid_to
    cancel_subscription(subscription_id=sub.id, passenger_id=passenger_id)

    periods = _periods(sub)
    assert len(periods) == 1
    assert periods[0].valid_to == first_end


def test_cancel_of_unknown_or_foreign_subscription_writes_no_history() -> None:
    owner = uuid.uuid4()
    sub = create_subscription(passenger_id=owner, entity_type=EntityType.LINE, entity_id="L-GREEN")
    with pytest.raises(SubscriptionNotFound):
        cancel_subscription(subscription_id=sub.id, passenger_id=uuid.uuid4())
    with pytest.raises(SubscriptionNotFound):
        cancel_subscription(subscription_id=uuid.uuid4(), passenger_id=owner)

    (period,) = _periods(sub)
    assert period.valid_to is None


def test_database_allows_only_one_open_period_per_subscription() -> None:
    passenger_id = uuid.uuid4()
    sub = create_subscription(passenger_id=passenger_id, entity_type=EntityType.LINE, entity_id="L-GOLD")
    with pytest.raises(IntegrityError), transaction.atomic():
        SubscriptionHistory.objects.create(
            subscription=sub,
            passenger_id=passenger_id,
            entity_type=sub.entity_type,
            entity_id=sub.entity_id,
            valid_from=datetime.datetime.now(datetime.UTC),
        )


def test_database_rejects_a_period_that_ends_before_it_starts() -> None:
    passenger_id = uuid.uuid4()
    sub = create_subscription(passenger_id=passenger_id, entity_type=EntityType.LINE, entity_id="L-SILVER")
    cancel_subscription(subscription_id=sub.id, passenger_id=passenger_id)
    start = datetime.datetime(2026, 1, 2, tzinfo=datetime.UTC)
    with pytest.raises(IntegrityError), transaction.atomic():
        SubscriptionHistory.objects.create(
            subscription=sub,
            passenger_id=passenger_id,
            entity_type=sub.entity_type,
            entity_id=sub.entity_id,
            valid_from=start,
            valid_to=start - datetime.timedelta(seconds=1),
        )


def test_inbox_keeps_notifications_after_the_subscription_is_cancelled(
    passenger_client: Callable[[uuid.UUID], APIClient],
) -> None:
    passenger_id = uuid.uuid4()
    client = passenger_client(passenger_id)
    created = client.post(SUBSCRIPTIONS_URL, {"entityType": "LINE", "entityId": "L-ORANGE"}, format="json")
    assert created.status_code == 201
    event_id = uuid.uuid4()
    process_relevant_change(
        RelevantChangeEvent(
            event_id=event_id,
            change_type=ChangeType.DISRUPTION,
            entity_type=EntityType.LINE,
            entity_id="L-ORANGE",
            title="Orange line delay",
            body="Delays of 10 minutes",
            occurred_at=datetime.datetime.now(datetime.UTC),
        )
    )

    assert client.delete(f"{SUBSCRIPTIONS_URL}/{created.json()['id']}").status_code == 204

    inbox = client.get("/api/notifications/v1/inbox")
    assert inbox.status_code == 200
    assert [item["title"] for item in inbox.json()["items"]] == ["Orange line delay"]
    sub = Subscription.objects.get(id=created.json()["id"])
    (period,) = _periods(sub)
    assert period.valid_to is not None


def test_migration_backfill_opens_one_period_per_existing_subscription() -> None:
    """Rows created before the history table existed get their current period (migration 0003)."""
    from importlib import import_module

    from django.apps import apps
    from django.db import connection

    backfill = import_module("subscriptions.migrations.0003_subscriptionhistory").backfill_periods
    created = datetime.datetime(2026, 3, 1, 8, 0, tzinfo=datetime.UTC)
    cancelled = created + datetime.timedelta(days=3)
    active = Subscription.objects.create(passenger_id=uuid.uuid4(), entity_type="LINE", entity_id="L-A")
    ended = Subscription.objects.create(passenger_id=uuid.uuid4(), entity_type="STOP", entity_id="S-B", active=False)
    legacy = Subscription.objects.create(passenger_id=uuid.uuid4(), entity_type="TRIP", entity_id="T-C", active=False)
    Subscription.objects.filter(id__in=[active.id, ended.id, legacy.id]).update(created_at=created)
    Subscription.objects.filter(id=ended.id).update(cancelled_at=cancelled)

    backfill(apps, connection.schema_editor())

    by_sub = {row.subscription_id: row for row in SubscriptionHistory.objects.all()}
    assert len(by_sub) == 3
    assert (by_sub[active.id].valid_from, by_sub[active.id].valid_to) == (created, None)
    assert (by_sub[ended.id].valid_from, by_sub[ended.id].valid_to) == (created, cancelled)
    # Cancelled before cancelled_at existed: the last update is the best known end, never before the start.
    assert by_sub[legacy.id].valid_to is not None and by_sub[legacy.id].valid_to >= created
