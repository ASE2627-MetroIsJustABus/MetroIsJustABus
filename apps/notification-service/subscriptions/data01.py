"""Owning notification store observations; consumers create results through production AMQP."""

from typing import Any  # Any: service-owned management JSON

from metro_common.testdata import id_for

from inbox.models import InboxEvent, InboxNotification
from notifications.models import NotificationRecord
from subscriptions.models import Subscription


def inspect_dataset() -> dict[str, Any]:
    return {
        "subscriptions": list(
            Subscription.objects.filter(passenger_id=id_for("user:passenger"))
            .order_by("entity_type")
            .values("entity_type", "entity_id", "active")
        ),
        "purchase_confirmations": InboxNotification.objects.filter(
            passenger_id=id_for("user:passenger"), title="Purchase confirmed"
        ).count(),
        "change_notifications": InboxNotification.objects.filter(passenger_id=id_for("user:passenger"))
        .exclude(title="Purchase confirmed")
        .count(),
        "records": NotificationRecord.objects.filter(passenger_id=id_for("user:passenger")).count(),
        "event_types": sorted(InboxEvent.objects.values_list("event_type", flat=True)),
    }


def run_action(action: str) -> dict[str, Any]:
    raise ValueError("Notification results must be produced by the real consumer, never seeded")
