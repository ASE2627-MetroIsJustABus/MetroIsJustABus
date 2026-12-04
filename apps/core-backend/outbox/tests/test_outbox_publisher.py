"""Unit and persistence tests for the RabbitMQ OutboxPublisher and publish_outbox command."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from metro_common.events import ScheduleChangedV1, build_core_event_envelope

from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE, OutboxPublisher
from outbox.services import enqueue


class _FixedClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


class _FakeConfirmChannel:
    def __init__(self, *, confirm_results: list[bool] | None = None, return_on_call: int | None = None) -> None:
        self.confirm_results = list(confirm_results or [])
        self.return_on_call = return_on_call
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


def _create_pending_outbox_event(*, key_suffix: str, correlation_id: str) -> OutboxEvent:
    from django.db import transaction

    payload = ScheduleChangedV1(
        entity_id="line-1",
        schedule_id="11111111-1111-1111-1111-111111111111",
        action="PUBLISHED",
        status="PUBLISHED",
        revision=1,
        version=1,
        title="Line 1 published",
        line_id="line-1",
    )
    envelope = build_core_event_envelope(
        payload,
        event_key=f"test-outbox:{key_suffix}",
        occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
        correlation_id=correlation_id,
    )
    with transaction.atomic():
        return enqueue(envelope=envelope, routing_key=payload.ROUTING_KEY)


@pytest.mark.django_db
@pytest.mark.req("FR-064", "FR-093")
def test_outbox_publisher_publishes_with_confirms_and_mandatory_routing() -> None:
    row = _create_pending_outbox_event(key_suffix="ok", correlation_id="corr-outbox-1")
    channel = _FakeConfirmChannel()
    published_at = datetime(2026, 6, 10, 9, 1, tzinfo=UTC)
    publisher = OutboxPublisher(channel=channel, clock=_FixedClock(published_at))

    result = publisher.publish_pending(batch_size=10)

    assert result.published == 1
    assert result.failed == 0
    assert result.published_event_ids == (row.event_id,)
    assert channel.declared_exchanges == [(DEFAULT_EXCHANGE, "topic", True)]
    assert channel.confirm_enabled is True
    assert len(channel.published) == 1
    msg = channel.published[0]
    assert msg["exchange"] == DEFAULT_EXCHANGE
    assert msg["routing_key"] == "core.schedule.changed"
    assert msg["mandatory"] is True
    assert msg["properties"].delivery_mode == 2
    assert msg["properties"].message_id == str(row.event_id)
    assert msg["properties"].correlation_id == "corr-outbox-1"

    row.refresh_from_db()
    assert row.status == OutboxEvent.Status.PUBLISHED
    assert row.attempts == 1
    assert row.published_at == published_at


@pytest.mark.django_db
@pytest.mark.req("FR-064", "FR-093")
def test_outbox_publisher_keeps_unconfirmed_or_unroutable_events_pending_for_retry() -> None:
    first = _create_pending_outbox_event(key_suffix="unconfirmed", correlation_id="corr-retry-1")
    second = _create_pending_outbox_event(key_suffix="unroutable", correlation_id="corr-retry-2")
    # Pass 1: first unconfirmed (False), second returned as NO_ROUTE.
    channel = _FakeConfirmChannel(confirm_results=[False, True], return_on_call=2)
    publisher = OutboxPublisher(channel=channel, clock=_FixedClock(datetime(2026, 6, 10, 9, 5, tzinfo=UTC)))

    first_pass = publisher.publish_pending(batch_size=10)
    assert first_pass.published == 0
    assert first_pass.failed == 2

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == OutboxEvent.Status.PENDING
    assert first.attempts == 1
    assert second.status == OutboxEvent.Status.PENDING
    assert second.attempts == 1

    # Pass 2: broker confirms and routes both, preserving exact event_id.
    channel.return_on_call = None
    channel.confirm_results = [True, True]
    second_pass = publisher.publish_pending(batch_size=10)

    assert second_pass.published == 2
    assert second_pass.failed == 0
    assert second_pass.published_event_ids == (first.event_id, second.event_id)

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == OutboxEvent.Status.PUBLISHED
    assert first.attempts == 2
    assert second.status == OutboxEvent.Status.PUBLISHED
    assert second.attempts == 2


@pytest.mark.django_db
@pytest.mark.req("FR-093")
def test_publish_outbox_management_command_once(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_publisher = Mock()
    fake_publisher.publish_pending.return_value = Mock(published=2, failed=0)
    monkeypatch.setattr("outbox.management.commands.publish_outbox.OutboxPublisher", lambda **_: fake_publisher)

    call_command("publish_outbox", "--once", "--batch-size", "25")

    fake_publisher.publish_pending.assert_called_once_with(batch_size=25)
    fake_publisher.close.assert_called_once_with()
