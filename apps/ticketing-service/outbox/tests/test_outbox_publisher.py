"""Tests for the ticketing OutboxPublisher and publish_outbox command with a fake AMQP channel (FR-036, NFR-015)."""

import json
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any  # Any: pika properties/method objects and the fake channel's callback
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from metro_common.events import EventEnvelope, TicketPurchasedV1

from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE, OutboxPublisher
from outbox.services import enqueue


class _FixedClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


class _FakeConfirmChannel:
    """Fake pika channel: confirm result, broker return or exception per basic_publish call."""

    def __init__(
        self,
        *,
        confirm_results: list[bool] | None = None,
        return_on_call: int | None = None,
        raise_on_call: int | None = None,
        on_publish: Callable[[str], None] | None = None,
    ) -> None:
        self.confirm_results = list(confirm_results or [])
        self.return_on_call = return_on_call
        self.raise_on_call = raise_on_call
        self.on_publish = on_publish
        self.calls = 0
        self.declared_exchanges: list[tuple[str, str, bool]] = []
        self.confirm_enabled = False
        self.return_callback: Any = None
        self.published: list[dict[str, Any]] = []
        self.is_closed = False

    def exchange_declare(self, *, exchange: str, exchange_type: str, durable: bool) -> None:
        self.declared_exchanges.append((exchange, exchange_type, durable))

    def confirm_delivery(self) -> None:
        self.confirm_enabled = True

    def add_on_return_callback(self, callback: Any) -> None:
        self.return_callback = callback

    def basic_publish(
        self,
        *,
        exchange: str,
        routing_key: str,
        body: bytes,
        properties: Any,
        mandatory: bool,
    ) -> bool:
        self.calls += 1
        if self.on_publish is not None:
            self.on_publish(properties.message_id)
        if self.raise_on_call == self.calls:
            raise ConnectionError("broker connection lost")
        if self.return_on_call == self.calls and self.return_callback is not None:
            method = type("ReturnMethod", (), {"reply_code": 312, "reply_text": "NO_ROUTE"})()
            self.return_callback(self, method, properties, body)
        self.published.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "body": body,
                "properties": properties,
                "mandatory": mandatory,
            }
        )
        if self.confirm_results:
            return self.confirm_results.pop(0)
        return True

    def close(self) -> None:
        self.is_closed = True


def _pending_ticket_purchased(*, correlation_id: str = "corr-outbox") -> OutboxEvent:
    issued_at = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    payload = TicketPurchasedV1(
        purchase_id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        passenger_id=uuid.uuid4(),
        ticket_type_id=uuid.uuid4(),
        price_cents=150,
        currency="EUR",
        issued_at=issued_at,
    )
    envelope = EventEnvelope(
        event_id=uuid.uuid4(),
        type=TicketPurchasedV1.TYPE,
        version=TicketPurchasedV1.VERSION,
        producer="ticketing-service",
        occurred_at=issued_at,
        correlation_id=correlation_id,
        payload=payload.model_dump(mode="json", by_alias=True),
    )
    with transaction.atomic():
        return enqueue(envelope=envelope, routing_key=TicketPurchasedV1.ROUTING_KEY)


def _publisher(channel: _FakeConfirmChannel, minute: int = 1) -> OutboxPublisher:
    return OutboxPublisher(channel=channel, clock=_FixedClock(datetime(2026, 12, 7, 9, minute, tzinfo=UTC)))


@pytest.mark.django_db
@pytest.mark.req("FR-036", "NFR-015")
def test_publishes_pending_event_with_confirms_and_mandatory_routing() -> None:
    row = _pending_ticket_purchased(correlation_id="corr-outbox-1")
    channel = _FakeConfirmChannel()

    result = _publisher(channel).publish_pending(batch_size=10)

    assert (result.published, result.failed, result.published_event_ids) == (1, 0, (row.event_id,))
    assert channel.declared_exchanges == [(DEFAULT_EXCHANGE, "topic", True)]
    assert channel.confirm_enabled is True
    msg = channel.published[0]
    assert msg["exchange"] == "metro.events"
    assert msg["routing_key"] == "ticketing.ticket.purchased"
    assert msg["mandatory"] is True
    assert msg["properties"].delivery_mode == 2
    assert msg["properties"].message_id == str(row.event_id)
    assert msg["properties"].correlation_id == "corr-outbox-1"
    assert json.loads(msg["body"]) == row.body
    row.refresh_from_db()
    assert row.status == OutboxEvent.Status.PUBLISHED
    assert row.attempts == 1
    assert row.published_at == datetime(2026, 12, 7, 9, 1, tzinfo=UTC)


@pytest.mark.django_db
@pytest.mark.req("NFR-015")
def test_marks_published_only_after_the_broker_confirms() -> None:
    row = _pending_ticket_purchased()
    statuses_while_publishing: list[str] = []

    def record_status(_message_id: str) -> None:
        statuses_while_publishing.append(OutboxEvent.objects.get(id=row.id).status)

    _publisher(_FakeConfirmChannel(on_publish=record_status)).publish_pending()

    assert statuses_while_publishing == [OutboxEvent.Status.PENDING]
    row.refresh_from_db()
    assert row.status == OutboxEvent.Status.PUBLISHED


@pytest.mark.django_db
@pytest.mark.req("NFR-015")
@pytest.mark.parametrize(
    "channel_kwargs",
    [
        pytest.param({"confirm_results": [False]}, id="nack"),
        pytest.param({"return_on_call": 1}, id="returned-unroutable"),
        pytest.param({"raise_on_call": 1}, id="publish-exception"),
    ],
)
def test_failed_publish_leaves_event_pending(channel_kwargs: dict[str, Any]) -> None:
    row = _pending_ticket_purchased()

    result = _publisher(_FakeConfirmChannel(**channel_kwargs)).publish_pending()

    assert (result.published, result.failed) == (0, 1)
    row.refresh_from_db()
    assert row.status == OutboxEvent.Status.PENDING
    assert row.attempts == 1
    assert row.published_at is None


@pytest.mark.django_db
@pytest.mark.req("NFR-015")
def test_retry_republishes_with_the_same_event_id() -> None:
    row = _pending_ticket_purchased()
    channel = _FakeConfirmChannel(confirm_results=[False, True])
    publisher = _publisher(channel)

    first = publisher.publish_pending()
    second = publisher.publish_pending()

    assert (first.published, first.failed) == (0, 1)
    assert second.published_event_ids == (row.event_id,)
    message_ids = [msg["properties"].message_id for msg in channel.published]
    body_event_ids = [json.loads(msg["body"])["eventId"] for msg in channel.published]
    assert message_ids == [str(row.event_id)] * 2
    assert body_event_ids == [str(row.event_id)] * 2
    row.refresh_from_db()
    assert (row.status, row.attempts) == (OutboxEvent.Status.PUBLISHED, 2)


@pytest.mark.django_db(transaction=True)
@pytest.mark.req("NFR-015")
def test_skips_rows_locked_by_another_relay() -> None:
    if not connection.features.has_select_for_update_skip_locked:
        pytest.skip("needs a database with SELECT ... FOR UPDATE SKIP LOCKED (PostgreSQL, as in CI)")
    locked = _pending_ticket_purchased()
    free = _pending_ticket_purchased()
    lock_held = threading.Event()
    release = threading.Event()

    def other_relay_holds_lock() -> None:
        try:
            with transaction.atomic():
                OutboxEvent.objects.select_for_update().get(id=locked.id)
                lock_held.set()
                release.wait(timeout=10)
        finally:
            connection.close()

    other = threading.Thread(target=other_relay_holds_lock)
    other.start()
    try:
        assert lock_held.wait(timeout=10)
        channel = _FakeConfirmChannel()
        result = _publisher(channel).publish_pending()
    finally:
        release.set()
        other.join(timeout=10)

    assert result.published_event_ids == (free.event_id,)
    assert [msg["properties"].message_id for msg in channel.published] == [str(free.event_id)]
    locked.refresh_from_db()
    assert (locked.status, locked.attempts) == (OutboxEvent.Status.PENDING, 0)


@pytest.mark.django_db
@pytest.mark.req("FR-036")
def test_publish_outbox_management_command_once(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_publisher = Mock()
    fake_publisher.publish_pending.return_value = Mock(published=2, failed=0)
    monkeypatch.setattr("outbox.management.commands.publish_outbox.OutboxPublisher", lambda **_: fake_publisher)

    call_command("publish_outbox", "--once", "--batch-size", "25")

    fake_publisher.publish_pending.assert_called_once_with(batch_size=25)
    fake_publisher.close.assert_called_once_with()


@pytest.mark.unit
@pytest.mark.req("NFR-015")
def test_continuous_relay_waits_after_failure_and_closes_on_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = Mock()
    publisher.publish_pending.return_value = Mock(published=0, failed=1)
    stop = Mock()
    stop.is_set.side_effect = [False, True]
    monkeypatch.setattr("outbox.management.commands.publish_outbox.OutboxPublisher", lambda **_: publisher)
    monkeypatch.setattr("outbox.management.commands.publish_outbox.threading.Event", lambda: stop)
    monkeypatch.setattr("outbox.management.commands.publish_outbox.signal.signal", Mock())

    call_command("publish_outbox", "--poll-interval", "2")

    stop.wait.assert_called_once_with(timeout=2.0)
    publisher.close.assert_called_once_with()


@pytest.mark.django_db
@pytest.mark.req("FR-051", "NFR-015")
def test_hundred_failed_validations_do_not_starve_newer_ticket_purchased_events() -> None:
    issued_at = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    # Create 100 failed TicketValidated rows (attempts=1) followed by 1 fresh TicketPurchased row (attempts=0).
    for _ in range(100):
        OutboxEvent.objects.create(
            event_id=uuid.uuid4(),
            event_type="TicketValidated",
            routing_key="ticketing.ticket.validated",
            body={"correlationId": "corr-val"},
            status=OutboxEvent.Status.PENDING,
            attempts=1,
        )

    purchased = _pending_ticket_purchased(correlation_id="corr-purchased-not-starved")
    channel = _FakeConfirmChannel()

    result = OutboxPublisher(channel=channel, clock=_FixedClock(issued_at)).publish_pending(batch_size=100)

    assert purchased.event_id in result.published_event_ids
    purchased.refresh_from_db()
    assert purchased.status == OutboxEvent.Status.PUBLISHED
