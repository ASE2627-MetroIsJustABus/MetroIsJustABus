"""Personal confirmation, atomic processing and broker dispatch (FR-036, NFR-015)."""

import copy
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any  # Any: JSON event dictionaries and fake AMQP frames
from unittest.mock import Mock, patch

import pytest
from django.db import connection, connections
from jsonschema import ValidationError
from metro_common.events import EventEnvelope, TicketPurchasedV1

from inbox.models import InboxEvent, InboxNotification
from notifications.events.consumer import DEFAULT_ROUTING_KEYS, NotificationEventConsumer
from notifications.events.handler import handle_event_message
from notifications.events.ticket_purchased import VALIDATOR
from notifications.models import DeliveryStatus, NotificationRecord
from preferences.models import NotificationChannel
from subscriptions.models import EntityType, Subscription

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-036", "NFR-015")]


@pytest.mark.contract
def test_runtime_validator_matches_committed_purchase_contract() -> None:
    schema_path = Path(__file__).resolve().parents[4] / "contracts/events/ticket-purchased.v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    for key in ("properties", "required", "$defs"):
        assert VALIDATOR.schema[key] == schema[key]


def purchase_event(passenger_id: uuid.UUID | None = None) -> dict[str, Any]:
    occurred = datetime(2026, 12, 7, 9, tzinfo=UTC)
    payload = TicketPurchasedV1(
        purchase_id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        passenger_id=passenger_id or uuid.uuid4(),
        ticket_type_id=uuid.uuid4(),
        price_cents=150,
        currency="EUR",
        issued_at=occurred,
    )
    return EventEnvelope(
        event_id=uuid.uuid4(),
        type=payload.TYPE,
        version=payload.VERSION,
        producer="ticketing-service",
        occurred_at=occurred,
        correlation_id="purchase-confirmation-test",
        payload=payload.model_dump(mode="json", by_alias=True),
    ).model_dump(mode="json", by_alias=True)


def test_personal_confirmation_without_subscriptions_or_preferences() -> None:
    event = purchase_event()
    assert not Subscription.objects.exists()
    success, status, records = handle_event_message(event)
    assert (success, status) == (True, "processed")
    assert len(records) == 1
    record = records[0]
    assert str(record.passenger_id) == event["payload"]["passengerId"]
    assert (record.channel, record.status, record.attempts) == (NotificationChannel.IN_APP, DeliveryStatus.DELIVERED, 1)
    notification = InboxNotification.objects.get()
    assert notification.title == "Purchase confirmed"
    assert event["payload"]["purchaseId"] in notification.body
    assert event["payload"]["ticketId"] in notification.body
    assert notification.entity_id == event["payload"]["ticketId"]
    assert notification.change_type == "TICKET_PURCHASED"
    inbox_event = InboxEvent.objects.get()
    assert str(inbox_event.event_id) == event["eventId"]
    assert inbox_event.correlation_id == event["correlationId"]
    assert inbox_event.payload == event["payload"]


def test_redelivery_is_deduplicated() -> None:
    event = purchase_event()
    handle_event_message(event)
    assert handle_event_message(event) == (True, "already_processed", [])
    assert InboxNotification.objects.count() == NotificationRecord.objects.count() == InboxEvent.objects.count() == 1


def test_distinct_purchases_for_same_passenger_are_activity_not_snapshots() -> None:
    passenger = uuid.uuid4()
    first, second = purchase_event(passenger), purchase_event(passenger)
    second["occurredAt"] = (datetime(2026, 12, 7, 9, tzinfo=UTC) - timedelta(days=1)).isoformat()
    handle_event_message(first)
    handle_event_message(second)
    assert InboxNotification.objects.filter(passenger_id=passenger).count() == 2
    assert NotificationRecord.objects.count() == InboxEvent.objects.count() == 2


def test_unrelated_passenger_with_subscription_receives_nothing() -> None:
    unrelated = uuid.uuid4()
    Subscription.objects.create(passenger_id=unrelated, entity_type=EntityType.LINE, entity_id="line-1")
    handle_event_message(purchase_event())
    assert not InboxNotification.objects.filter(passenger_id=unrelated).exists()
    assert not NotificationRecord.objects.filter(passenger_id=unrelated).exists()


def test_delivery_failure_rolls_back_all_state_and_replay_can_succeed() -> None:
    event = purchase_event()
    channel = Mock()
    method = SimpleNamespace(delivery_tag=1, routing_key=TicketPurchasedV1.ROUTING_KEY)
    consumer = NotificationEventConsumer(channel=channel)
    with patch(
        "notifications.events.ticket_purchased.NotificationRecord.objects.get_or_create", side_effect=RuntimeError
    ):
        success, _, _ = consumer.on_message(channel, method, None, event)
    assert not success
    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=1, requeue=False)
    assert InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 0
    assert consumer.on_message(channel, method, None, event)[0]
    assert InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 1


@pytest.mark.parametrize("defect", ["missing_passenger", "uuid", "version", "producer", "type", "price", "date"])
def test_invalid_or_unsupported_purchase_goes_to_existing_dlq_policy(defect: str) -> None:
    event = copy.deepcopy(purchase_event())
    if defect == "missing_passenger":
        del event["payload"]["passengerId"]
    elif defect == "uuid":
        event["payload"]["passengerId"] = "invalid"
    elif defect == "version":
        event["version"] = 2
    elif defect == "producer":
        event["producer"] = "wrong-service"
    elif defect == "type":
        event["type"] = "UnsupportedPurchase"
    elif defect == "price":
        event["payload"]["priceCents"] = "150"
    else:
        event["occurredAt"] = "not-a-date"
    channel = Mock()
    method = SimpleNamespace(delivery_tag=3, routing_key=TicketPurchasedV1.ROUTING_KEY)
    success, _, _ = NotificationEventConsumer(channel=channel).on_message(channel, method, None, event)
    assert not success
    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=3, requeue=False)
    assert InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 0


def test_invalid_replay_is_validated_before_inbox_deduplication() -> None:
    event = purchase_event()
    handle_event_message(event)
    event["version"] = 2
    with pytest.raises(ValidationError):
        handle_event_message(event)


@pytest.mark.django_db(transaction=True)
def test_routing_registration_and_ack_after_transaction_commit() -> None:
    channel = Mock()
    consumer = NotificationEventConsumer(channel=channel)
    consumer.setup_topology()
    assert TicketPurchasedV1.ROUTING_KEY in DEFAULT_ROUTING_KEYS
    channel.queue_bind.assert_any_call(
        queue=consumer.queue, exchange=consumer.exchange, routing_key=TicketPurchasedV1.ROUTING_KEY
    )

    def acknowledged(*, delivery_tag: int) -> None:
        assert delivery_tag == 1
        assert not connection.in_atomic_block
        assert (
            InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 1
        )

    channel.basic_ack.side_effect = acknowledged
    method = SimpleNamespace(delivery_tag=1, routing_key=TicketPurchasedV1.ROUTING_KEY)
    assert consumer.on_message(channel, method, None, purchase_event())[0]
    channel.basic_ack.assert_called_once_with(delivery_tag=1)


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_concurrent_redeliveries_create_one_confirmation() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent unique-inbox processing requires PostgreSQL")
    event = purchase_event()
    ready = threading.Barrier(2)

    def deliver() -> str:
        try:
            ready.wait(timeout=10)
            return handle_event_message(event)[1]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: deliver(), range(2)))
    assert sorted(results) == ["already_processed", "processed"]
    assert InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 1
