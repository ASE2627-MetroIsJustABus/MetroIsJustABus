"""PassengerAccountDeleted v1 consumer (FR-023, NFR-056, A-09).

Ends the passenger's subscriptions and preferences, keeps their history, and records the passenger as deleted so
no later event reaches them. Deduplicated by eventId through inbox_event like every consumed event.
"""

from typing import Any, Literal  # Any: incoming JSON values validated against the wire schema below

import structlog
from django.db import transaction
from jsonschema import Draft202012Validator, FormatChecker
from metro_common.events import EventEnvelope, PassengerAccountDeletedV1

from inbox.services import record_inbox_event
from notifications.models import DeletedPassenger, NotificationRecord
from preferences.models import NotificationPreference, PreferenceHistory
from subscriptions.models import Subscription, SubscriptionHistory

logger = structlog.get_logger(__name__)


class PassengerAccountDeletedEventV1(EventEnvelope):
    """Concrete wire envelope, bound exactly as contracts/generate_events.py binds it."""

    type: Literal["PassengerAccountDeleted"]
    version: Literal[1]
    producer: Literal["core-backend"]
    payload: PassengerAccountDeletedV1


VALIDATOR = Draft202012Validator(
    PassengerAccountDeletedEventV1.model_json_schema(by_alias=True, mode="serialization"),
    format_checker=FormatChecker(),
)


def handle_passenger_account_deleted(data: dict[str, Any]) -> tuple[bool, str, list[NotificationRecord]]:
    # Validate before deduplication: an invalid message is never acknowledged; the consumer dead-letters it.
    VALIDATOR.validate(data)
    event = PassengerAccountDeletedEventV1.model_validate(data)
    passenger_id = event.payload.passenger_id
    deleted_at = event.payload.deleted_at
    with transaction.atomic():
        _, created = record_inbox_event(
            event_id=event.event_id,
            event_type=event.type,
            producer=event.producer,
            correlation_id=event.correlation_id,
            payload=data["payload"],
        )
        if not created:
            return True, "already_processed", []

        DeletedPassenger.objects.get_or_create(
            passenger_id=passenger_id, defaults={"deleted_at": deleted_at, "event_id": event.event_id}
        )
        # End subscriptions; their history periods are closed and kept (FR-103, A-09).
        ended = Subscription.objects.filter(passenger_id=passenger_id, active=True).update(
            active=False, cancelled_at=deleted_at
        )
        SubscriptionHistory.objects.filter(passenger_id=passenger_id, valid_to__isnull=True).update(valid_to=deleted_at)
        # Disable preferences; the preference history is closed and kept (FR-068, A-09).
        NotificationPreference.objects.filter(passenger_id=passenger_id).update(enabled=False, enabled_change_types=[])
        PreferenceHistory.objects.filter(passenger_id=passenger_id, valid_to__isnull=True).update(valid_to=deleted_at)

    logger.info(
        "passenger_account_deleted_processed",
        event_id=str(event.event_id),
        passenger_id=str(passenger_id),
        subscriptions_ended=ended,
        correlation_id=event.correlation_id,
    )
    return True, "processed", []


def is_deleted_passenger(passenger_id: Any) -> bool:
    return DeletedPassenger.objects.filter(passenger_id=passenger_id).exists()
