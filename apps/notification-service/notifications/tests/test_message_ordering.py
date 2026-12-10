"""Message identity is independent of historical event order (MET-93)."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any  # Any: contract-validated JSON and Pika callback test doubles.

import pytest
from django.db import connection, connections
from metro_common.events import DisruptionCreatedV1, EventEnvelope

from inbox.models import InboxEvent, InboxNotification
from notifications.events import handler
from notifications.models import NotificationRecord
from preferences.models import NotificationChannel, PreferenceHistory
from preferences.services import set_preference
from subscriptions.models import EntityType, Subscription

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-014"), pytest.mark.req("FR-063")]


def change(event_id: uuid.UUID, occurred_at: datetime) -> dict[str, Any]:
    payload = DisruptionCreatedV1(
        disruption_id=uuid.UUID("00000000-0000-0000-0000-000000000093"),
        disruption_type="OTHER",
        action="CREATED",
        status="ACTIVE",
        version=1,
        title="Historical disruption",
        effective_from=occurred_at,
        source="STAFF",
        entity_type="LINE",
        entity_id="met93-line",
    )
    return EventEnvelope(
        event_id=event_id,
        type=payload.TYPE,
        version=1,
        producer="core-backend",
        occurred_at=occurred_at,
        correlation_id="met93-ordering",
        payload=payload.model_dump(mode="json", by_alias=True),
    ).model_dump(mode="json", by_alias=True)


def subscriber() -> uuid.UUID:
    person = uuid.uuid4()
    sub = Subscription.objects.create(passenger_id=person, entity_type=EntityType.LINE, entity_id="met93-line")
    Subscription.objects.filter(pk=sub.pk).update(created_at=datetime(2026, 1, 1, tzinfo=UTC))
    set_preference(passenger_id=person, channel=NotificationChannel.EMAIL, enabled=False, enabled_change_types=[])
    PreferenceHistory.objects.filter(passenger_id=person).update(valid_from=datetime(2026, 1, 1, tzinfo=UTC))
    return person


def test_transactional_inbox_result_wins_over_stale_precheck(monkeypatch: pytest.MonkeyPatch) -> None:
    event_id = uuid.uuid4()
    event = change(event_id, datetime(2026, 12, 1, tzinfo=UTC))
    handler.handle_event_message(event)
    monkeypatch.setattr(handler, "is_event_processed", lambda _: False)
    calls = []
    monkeypatch.setattr(handler, "process_relevant_change", lambda *a, **k: calls.append(True) or [])
    result = handler.handle_event_message(event)
    assert result == (True, "already_processed", [])
    assert calls == []
    assert InboxEvent.objects.filter(event_id=event_id).count() == 1


def test_distinct_historical_events_identical_payloads_and_repeated_replay() -> None:
    person = subscriber()
    t0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
    newer = change(uuid.uuid4(), t0 + timedelta(hours=1))
    older = change(uuid.uuid4(), t0)
    identical = {**older, "eventId": str(uuid.uuid4())}
    for index, event in enumerate((newer, older, identical), 1):
        assert handler.handle_event_message(event)[1] == "processed"
        assert InboxNotification.objects.filter(passenger_id=person).count() == index
    for _ in range(2):
        for event in (older, identical, newer):
            assert handler.handle_event_message(event)[1] == "already_processed"
    assert InboxEvent.objects.count() == 3
    assert InboxNotification.objects.filter(passenger_id=person).count() == 3
    assert NotificationRecord.objects.filter(passenger_id=person, channel=NotificationChannel.IN_APP).count() == 3


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_message_matches_once_on_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    if connection.vendor != "postgresql":
        pytest.skip("Requires real PostgreSQL transactional inbox uniqueness")
    subscriber()
    event = change(uuid.uuid4(), datetime(2026, 12, 1, tzinfo=UTC))
    barrier = Barrier(2, timeout=15)
    original = handler.is_event_processed
    calls = []
    matcher = handler.process_relevant_change

    def stale_precheck(event_id: uuid.UUID) -> bool:
        answer = original(event_id)
        barrier.wait()
        return answer

    def observed_matcher(*args: Any, **kwargs: Any) -> Any:
        calls.append(True)
        return matcher(*args, **kwargs)

    monkeypatch.setattr(handler, "is_event_processed", stale_precheck)
    monkeypatch.setattr(handler, "process_relevant_change", observed_matcher)

    def consume() -> str:
        connections.close_all()
        try:
            return handler.handle_event_message(event)[1]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(consume) for _ in range(2)]
        statuses = sorted(f.result(timeout=30) for f in futures)
    assert statuses == ["already_processed", "processed"]
    assert calls == [True]
    assert InboxEvent.objects.count() == 1
    assert InboxNotification.objects.count() == 1


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_real_broker_delayed_reordered_core_changes_and_purchases_after_restart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json
    from pathlib import Path

    import pika
    from jsonschema import Draft202012Validator, FormatChecker

    from notifications.events.consumer import NotificationEventConsumer
    from notifications.tests.test_ticket_purchased import purchase_event

    person = subscriber()
    t0 = datetime(2026, 12, 1, 10, tzinfo=UTC)
    changes = [change(uuid.uuid4(), t0 + timedelta(hours=1)), change(uuid.uuid4(), t0)]
    changes.append({**changes[1], "eventId": str(uuid.uuid4())})
    purchases = [purchase_event(person), purchase_event(person)]
    purchases[1]["occurredAt"] = purchases[1]["payload"]["issuedAt"] = t0.isoformat()
    schema = json.loads(
        (Path(__file__).resolve().parents[4] / "contracts/events/ticket-purchased.v1.schema.json").read_text()
    )
    for event in purchases:
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(event)
    queue = f"met93.notification.{uuid.uuid4().hex}"
    consumer = NotificationEventConsumer(queue=queue, dlq=f"{queue}.dlq", raise_on_error=True)
    deliveries = []

    def connect() -> None:
        consumer.setup_topology()
        original_ack = consumer.channel.basic_ack

        def ack(*args: Any, **kwargs: Any) -> Any:
            deliveries.append(kwargs["delivery_tag"])
            return original_ack(*args, **kwargs)

        monkeypatch.setattr(consumer.channel, "basic_ack", ack)

    def publish(events: list[dict[str, Any]]) -> None:
        consumer.channel.confirm_delivery()
        for event in events:
            key = "ticketing.ticket.purchased" if event["type"] == "TicketPurchased" else "core.disruption.created"
            consumer.channel.basic_publish(
                exchange=consumer.exchange,
                routing_key=key,
                body=json.dumps(event).encode(),
                mandatory=True,
                properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
            )

    try:
        connect()
        publish([changes[0], purchases[0]])
        assert consumer.consume_batch(20) == 2
        assert InboxEvent.objects.count() == InboxNotification.objects.count() == 2
        consumer.stop()
        consumer = NotificationEventConsumer(queue=queue, dlq=f"{queue}.dlq", raise_on_error=True)
        connect()
        replay = [changes[1], purchases[1], changes[2], changes[0], purchases[0]]
        publish(replay)
        assert consumer.consume_batch(20) == len(replay)
        assert InboxEvent.objects.count() == InboxNotification.objects.count() == 5
        assert NotificationRecord.objects.filter(channel=NotificationChannel.IN_APP).count() == 5
        publish(list(reversed([*changes, *purchases])) * 2)
        assert consumer.consume_batch(30) == 10
        assert InboxNotification.objects.filter(passenger_id=person).count() == 5
        assert len(deliveries) == 17
        assert consumer.channel.queue_declare(queue=queue, passive=True).method.message_count == 0
    finally:
        if consumer.channel is not None and consumer.channel.is_open:
            consumer.channel.queue_delete(queue=queue)
            consumer.channel.queue_delete(queue=f"{queue}.dlq")
        consumer.stop()


@pytest.mark.req("NFR-016")
def test_failed_dispatch_is_not_acknowledged_or_committed_as_processed() -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from notifications.events.consumer import NotificationEventConsumer

    subscriber()
    event = change(uuid.uuid4(), datetime(2026, 12, 1, tzinfo=UTC))

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("controlled dispatcher failure")

    channel = Mock()
    method = SimpleNamespace(delivery_tag=1, routing_key="core.disruption.created")
    consumer = NotificationEventConsumer(channel=channel, dispatchers={NotificationChannel.IN_APP: fail})
    result = consumer.on_message(channel, method, None, event)
    assert result[0] is False
    channel.basic_ack.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag=1, requeue=False)
    assert InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 0
    replay_channel = Mock()
    recovered = NotificationEventConsumer(channel=replay_channel)
    assert recovered.on_message(replay_channel, method, None, event)[0] is True
    replay_channel.basic_ack.assert_called_once_with(delivery_tag=1)
    assert InboxEvent.objects.count() == InboxNotification.objects.count() == NotificationRecord.objects.count() == 1
