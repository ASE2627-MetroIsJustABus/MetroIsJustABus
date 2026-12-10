"""Personal purchase confirmations, independent of network subscriptions (FR-036, NFR-015)."""

from typing import Any, Literal  # Any: incoming JSON values validated against the wire schema below

import structlog
from django.db import transaction
from django.utils.translation import gettext
from jsonschema import Draft202012Validator, FormatChecker
from metro_common.events import EventEnvelope, TicketPurchasedV1

from inbox.services import create_inbox_notification, record_inbox_event
from notifications.models import DeletedPassenger, DeliveryStatus, NotificationRecord
from preferences.models import NotificationChannel

logger = structlog.get_logger(__name__)


class TicketPurchasedEventV1(EventEnvelope):
    """Concrete wire envelope, bound exactly as contracts/generate_events.py binds it.

    Generate from the shared source models so validation also works in a service image,
    without requiring a repository-relative contracts/ directory at runtime.
    """

    type: Literal["TicketPurchased"]
    version: Literal[1]
    producer: Literal["ticketing-service"]
    payload: TicketPurchasedV1


VALIDATOR = Draft202012Validator(
    TicketPurchasedEventV1.model_json_schema(by_alias=True, mode="serialization"),
    format_checker=FormatChecker(),
)


def handle_ticket_purchased(data: dict[str, Any]) -> tuple[bool, str, list[NotificationRecord]]:
    # Validate before deduplication too: an invalid replay must never be acknowledged as valid.
    VALIDATOR.validate(data)
    event = TicketPurchasedEventV1.model_validate(data)
    payload = event.payload
    with transaction.atomic():
        inbox_event, created = record_inbox_event(
            event_id=event.event_id,
            event_type=event.type,
            producer=event.producer,
            correlation_id=event.correlation_id,
            payload=data["payload"],
        )
        # get_or_create's unique event_id serializes concurrent deliveries. The losing
        # transaction only sees the inbox row after the winning transaction commits.
        if not created:
            return True, "already_processed", []
        # NFR-056 / A-09: acknowledged once, but never delivered to a deleted account.
        if DeletedPassenger.objects.filter(passenger_id=payload.passenger_id).exists():
            logger.info("delivery_suppressed_deleted_passenger", event_id=str(event.event_id), event_type=event.type)
            return True, "suppressed_deleted_passenger", []

        create_inbox_notification(
            passenger_id=payload.passenger_id,
            event_id=event.event_id,
            title=gettext("Purchase confirmed"),
            body=gettext("Your purchase %(purchase_id)s is complete. Ticket %(ticket_id)s has been issued.")
            % {"purchase_id": payload.purchase_id, "ticket_id": payload.ticket_id},
            change_type="TICKET_PURCHASED",
            entity_type="TICKET",
            entity_id=str(payload.ticket_id),
        )
        record, _ = NotificationRecord.objects.get_or_create(
            event_id=event.event_id,
            passenger_id=payload.passenger_id,
            channel=NotificationChannel.IN_APP,
            defaults={
                "status": DeliveryStatus.DELIVERED,
                "attempts": 1,
                "last_attempt_at": inbox_event.processed_at,
            },
        )

    logger.info(
        "event_consumed_and_processed",
        event_id=str(event.event_id),
        event_type=event.type,
        producer=event.producer,
        correlation_id=event.correlation_id,
        dispatched_records_count=1,
    )
    return True, "processed", [record]
