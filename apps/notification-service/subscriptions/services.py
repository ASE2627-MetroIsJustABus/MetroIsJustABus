import datetime
import uuid

import structlog
from django.db import transaction

from subscriptions.exceptions import InvalidEntityType, SubscriptionAlreadyExists, SubscriptionNotFound
from subscriptions.models import EntityType, Subscription, SubscriptionHistory

logger = structlog.get_logger(__name__)


def _open_period(subscription: Subscription, now: datetime.datetime) -> None:
    """Start a subscribed period; called in the transaction that activates the subscription (FR-103)."""
    SubscriptionHistory.objects.create(
        subscription=subscription,
        passenger_id=subscription.passenger_id,
        entity_type=subscription.entity_type,
        entity_id=subscription.entity_id,
        valid_from=now,
    )


def _close_period(subscription: Subscription, now: datetime.datetime) -> None:
    """End the open subscribed period; called in the transaction that cancels the subscription (FR-103)."""
    SubscriptionHistory.objects.filter(subscription=subscription, valid_to__isnull=True).update(valid_to=now)


def create_subscription(passenger_id: uuid.UUID, entity_type: str, entity_id: str) -> Subscription:
    if entity_type not in EntityType.values:
        raise InvalidEntityType()

    entity_id = entity_id.strip()
    if not entity_id:
        raise InvalidEntityType()

    with transaction.atomic():
        existing = (
            Subscription.objects.select_for_update()
            .filter(
                passenger_id=passenger_id,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            .first()
        )

        if existing:
            if existing.active:
                raise SubscriptionAlreadyExists()
            _apply_status(existing, True, datetime.datetime.now(datetime.UTC))
            logger.info(
                "subscription_reactivated",
                subscription_id=str(existing.id),
                passenger_id=str(passenger_id),
                entity_type=entity_type,
                entity_id=entity_id,
            )
            return existing

        subscription = Subscription.objects.create(
            passenger_id=passenger_id,
            entity_type=entity_type,
            entity_id=entity_id,
            active=True,
        )
        _open_period(subscription, subscription.created_at)
        logger.info(
            "subscription_created",
            subscription_id=str(subscription.id),
            passenger_id=str(passenger_id),
            entity_type=entity_type,
            entity_id=entity_id,
        )
        return subscription


def _apply_status(subscription: Subscription, active: bool, now: datetime.datetime) -> None:
    """Flip the subscription row and open or close its history period in the caller's transaction."""
    subscription.active = active
    subscription.cancelled_at = None if active else now
    subscription.save(update_fields=["active", "cancelled_at", "updated_at"])
    if active:
        _open_period(subscription, now)
    else:
        _close_period(subscription, now)


def update_subscription_status(subscription_id: uuid.UUID, passenger_id: uuid.UUID, active: bool) -> Subscription:
    with transaction.atomic():
        subscription = (
            Subscription.objects.select_for_update().filter(id=subscription_id, passenger_id=passenger_id).first()
        )
        if not subscription:
            raise SubscriptionNotFound()
        if subscription.active != active:
            _apply_status(subscription, active, datetime.datetime.now(datetime.UTC))
    logger.info(
        "subscription_status_updated",
        subscription_id=str(subscription.id),
        passenger_id=str(passenger_id),
        active=active,
    )
    return subscription


def cancel_subscription(subscription_id: uuid.UUID, passenger_id: uuid.UUID) -> None:
    update_subscription_status(subscription_id=subscription_id, passenger_id=passenger_id, active=False)
