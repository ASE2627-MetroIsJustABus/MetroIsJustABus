"""NFR-013 retry-safety cell for notifications that had no test: distinct events are not merged (MET-92)."""

import uuid

import pytest

from inbox.models import InboxEvent, InboxNotification
from notifications.events.handler import handle_event_message
from notifications.models import NotificationRecord
from notifications.tests.test_ticket_purchased import purchase_event

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-036", "NFR-013")]


def test_distinct_events_for_one_passenger_each_notify_once_even_when_redelivered() -> None:
    """The dedup scope is the eventId: two purchases by one passenger give two confirmations, redeliveries none."""
    first = purchase_event()
    second = purchase_event(passenger_id=uuid.UUID(first["payload"]["passengerId"]))
    assert first["eventId"] != second["eventId"]

    statuses = [handle_event_message(event)[1] for event in (first, second, second, first)]

    assert statuses == ["processed", "processed", "already_processed", "already_processed"]
    assert InboxEvent.objects.count() == 2
    assert InboxNotification.objects.filter(passenger_id=first["payload"]["passengerId"]).count() == 2
    assert NotificationRecord.objects.count() == 2
    assert {str(record.event_id) for record in NotificationRecord.objects.all()} == {
        first["eventId"],
        second["eventId"],
    }
