"""NFR-015: consumption interrupted after the local commit but before the ack (MET-94).

The broker redelivers an unacknowledged message when the consumer's connection dies. The notification handler commits
the inbox event and the notification in one transaction before acking, so the redelivery must be recognised by the
inbox and leave exactly one effect.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from metro_common.events import TicketPurchasedV1

from inbox.models import InboxEvent, InboxNotification
from notifications.events.consumer import NotificationEventConsumer
from notifications.models import NotificationRecord
from notifications.tests.test_ticket_purchased import purchase_event

pytestmark = [pytest.mark.django_db, pytest.mark.req("NFR-015", "NFR-013")]


def effects() -> tuple[int, int, int]:
    return InboxEvent.objects.count(), InboxNotification.objects.count(), NotificationRecord.objects.count()


def test_connection_lost_after_commit_before_ack_redelivery_is_acked_with_one_effect() -> None:
    event = purchase_event()
    method = SimpleNamespace(delivery_tag=7, routing_key=TicketPurchasedV1.ROUTING_KEY)

    # First delivery: the handler commits, then the connection is gone, so neither ack nor nack reaches the broker.
    lost = Mock()
    lost.basic_ack.side_effect = ConnectionError("connection lost before ack")
    lost.basic_nack.side_effect = ConnectionError("connection lost")
    with pytest.raises(ConnectionError):
        NotificationEventConsumer(channel=lost).on_message(lost, method, None, event)
    assert effects() == (1, 1, 1)  # the local transaction committed before the ack was attempted

    # The broker redelivers the unacknowledged message on a new connection.
    channel = Mock()
    redelivery = SimpleNamespace(delivery_tag=1, routing_key=TicketPurchasedV1.ROUTING_KEY, redelivered=True)
    success, status, records = NotificationEventConsumer(channel=channel).on_message(channel, redelivery, None, event)

    assert (success, status, records) == (True, "already_processed", [])
    channel.basic_ack.assert_called_once_with(delivery_tag=1)
    channel.basic_nack.assert_not_called()
    assert effects() == (1, 1, 1)
