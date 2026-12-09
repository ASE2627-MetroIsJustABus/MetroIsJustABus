"""Test-only real AMQP commit/ack interruption, absent from runtime images."""

import json
import time
from typing import Any  # Any: AMQP frames and compact semantic evidence

from django.conf import settings
from django.db import connection

from inbox.models import InboxEvent, InboxNotification
from notifications.events.consumer import NotificationEventConsumer
from notifications.models import NotificationRecord


class AckLost(BaseException):
    """Model worker termination, bypassing normal exception-to-DLQ handling."""


def counts(event_id: str) -> dict[str, Any]:
    return {
        "processed": InboxEvent.objects.filter(event_id=event_id).count(),
        "records": NotificationRecord.objects.filter(event_id=event_id).count(),
        "inbox": InboxNotification.objects.filter(event_id=event_id).count(),
        "channels": list(NotificationRecord.objects.filter(event_id=event_id).values_list("channel", flat=True)),
        "attempts": list(NotificationRecord.objects.filter(event_id=event_id).values_list("attempts", flat=True)),
    }


def get(consumer: NotificationEventConsumer) -> tuple[Any, Any, bytes]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        method, properties, body = consumer.channel.basic_get(queue=consumer.queue, auto_ack=False)
        if method is not None:
            return method, properties, body
        consumer.connection.process_data_events(time_limit=0.1)
    raise TimeoutError("Expected real broker delivery did not arrive")


def run() -> dict[str, Any]:
    assert settings.DATA01_TARGET.startswith("data01-") and connection.vendor == "postgresql"
    consumer = NotificationEventConsumer(raise_on_error=True)
    consumer.setup_topology()
    before: dict[str, Any] = {}
    try:
        method, properties, body = get(consumer)
        event_id = json.loads(body)["eventId"]
        assert not method.redelivered and counts(event_id)["processed"] == 0

        def lose_ack(*, delivery_tag: int) -> None:
            assert delivery_tag == method.delivery_tag and not connection.in_atomic_block
            connection.close()  # Reopened DB connection sees committed rows, not ORM cache.
            before.update(counts(event_id))
            assert before == {"processed": 1, "records": 1, "inbox": 1, "channels": ["IN_APP"], "attempts": [1]}
            consumer.connection.close()  # No ack/nack; broker must redeliver.
            raise AckLost()

        consumer.channel.basic_ack = lose_ack
        try:
            consumer.on_message(consumer.channel, method, properties, body)
        except AckLost:
            pass
        else:
            raise AssertionError("Post-commit ack barrier was not reached")
    finally:
        consumer.stop()
    recovered = NotificationEventConsumer(raise_on_error=True)
    observed = []
    try:
        recovered.setup_topology()
        method, properties, body = get(recovered)
        assert method.redelivered and json.loads(body)["eventId"] == event_id
        success, status, _ = recovered.on_message(recovered.channel, method, properties, body)
        assert success and status == "already_processed" and counts(event_id) == before
        observed.append({"event_id": event_id, "redelivered": True, "status": status})
        for _ in range(10):
            method, properties, body = recovered.channel.basic_get(queue=recovered.queue, auto_ack=False)
            if method is None:
                break
            success, status, _ = recovered.on_message(recovered.channel, method, properties, body)
            assert success
            observed.append(
                {"event_id": json.loads(body)["eventId"], "redelivered": bool(method.redelivered), "status": status}
            )
        else:
            raise AssertionError("Unexpected message growth")
        ids = set(InboxEvent.objects.values_list("event_id", flat=True))
        assert len(ids) == 3 and all(counts(str(e)) == before for e in ids)
        assert any(o["event_id"] != event_id and o["status"] == "processed" for o in observed)
        assert any(
            o["event_id"] == event_id and o["status"] == "already_processed" and not o["redelivered"] for o in observed
        )
        return {
            "post_commit_pre_ack": before,
            "ack_connection_closed": True,
            "recovery": observed,
            "distinct_events": len(ids),
            "notification_records": NotificationRecord.objects.count(),
            "inbox_records": InboxNotification.objects.count(),
        }
    finally:
        recovered.stop()
