"""Trace FR-093 disruption lifecycle events through RabbitMQ consumer and inbox notifications."""

import fnmatch
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from metro_common.events import (
    DisruptionClosedV1,
    DisruptionCreatedV1,
    DisruptionUpdatedV1,
    TripDelayedV1,
    TripRestoredV1,
    build_core_event_envelope,
)

from inbox.models import InboxEvent
from inbox.selectors import list_passenger_notifications
from notifications.events.consumer import DEFAULT_EXCHANGE, DEFAULT_QUEUE, NotificationEventConsumer
from notifications.models import DeliveryStatus, NotificationRecord
from preferences.models import NotificationChannel, NotificationPreference
from subscriptions.models import Subscription


class _TopicBrokerChannel:
    """In-memory topic exchange channel that routes core.# messages into consumer queue."""

    def __init__(self) -> None:
        self.bindings: list[tuple[str, str, str]] = []
        self.queues: dict[str, list[tuple[int, bytes]]] = {}
        self.acked_tags: list[int] = []
        self.nacked_tags: list[int] = []
        self._delivery_tag = 0

    def exchange_declare(self, exchange: str, exchange_type: str = "topic", durable: bool = True) -> None:
        pass

    def queue_declare(self, queue: str, durable: bool = True, arguments: dict[str, Any] | None = None) -> None:
        self.queues.setdefault(queue, [])

    def queue_bind(self, queue: str, exchange: str, routing_key: str) -> None:
        self.queues.setdefault(queue, [])
        self.bindings.append((queue, exchange, routing_key))

    def publish_raw(self, *, exchange: str, routing_key: str, body: bytes) -> None:
        for queue, bound_exchange, pattern in self.bindings:
            glob_pattern = pattern.replace("#", "*")
            if bound_exchange == exchange and fnmatch.fnmatch(routing_key, glob_pattern):
                self._delivery_tag += 1
                self.queues[queue].append((self._delivery_tag, body))

    def basic_get(self, queue: str, auto_ack: bool = False) -> tuple[Any, Any, bytes | None]:
        messages = self.queues.get(queue, [])
        if not messages:
            return None, None, None
        tag, body = messages.pop(0)
        method_frame = type("MethodFrame", (), {"delivery_tag": tag})()
        if auto_ack:
            self.acked_tags.append(tag)
        return method_frame, None, body

    def basic_ack(self, delivery_tag: int) -> None:
        self.acked_tags.append(delivery_tag)

    def basic_nack(self, delivery_tag: int, requeue: bool = False) -> None:
        self.nacked_tags.append(delivery_tag)


def _create_passenger(
    *,
    subscriptions: list[tuple[str, str]],
    in_app_types: list[str],
    email_types: list[str],
) -> uuid.UUID:
    passenger_id = uuid.uuid4()
    for entity_type, entity_id in subscriptions:
        Subscription.objects.create(
            passenger_id=passenger_id,
            entity_type=entity_type,
            entity_id=entity_id,
            active=True,
        )
    NotificationPreference.objects.create(
        passenger_id=passenger_id,
        channel=NotificationChannel.IN_APP,
        enabled=bool(in_app_types),
        enabled_change_types=in_app_types,
    )
    NotificationPreference.objects.create(
        passenger_id=passenger_id,
        channel=NotificationChannel.EMAIL,
        enabled=bool(email_types),
        enabled_change_types=email_types,
    )
    return passenger_id


@pytest.mark.django_db
@pytest.mark.req("FR-093", "FR-063")
def test_disruption_create_update_extend_close_triggers_targeted_notifications() -> None:
    """Trace Disruption* and Trip* events through NotificationEventConsumer and retain inbox/correlation evidence."""
    broker = _TopicBrokerChannel()
    consumer = NotificationEventConsumer(channel=broker, raise_on_error=True)
    consumer.setup_topology()

    line_1_id = str(uuid.uuid4())
    stop_a_id = str(uuid.uuid4())
    trip_1_id = str(uuid.uuid4())
    unrelated_line_id = str(uuid.uuid4())
    disruption_id = uuid.uuid4()

    p_line_disruption = _create_passenger(
        subscriptions=[("LINE", line_1_id)],
        in_app_types=["DISRUPTION"],
        email_types=["DISRUPTION"],
    )
    p_stop_overlapping = _create_passenger(
        subscriptions=[("LINE", line_1_id), ("STOP", stop_a_id)],
        in_app_types=["DISRUPTION", "DELAY"],
        email_types=[],
    )
    p_trip_delay = _create_passenger(
        subscriptions=[("TRIP", trip_1_id)],
        in_app_types=["DELAY"],
        email_types=[],
    )
    p_unrelated = _create_passenger(
        subscriptions=[("LINE", unrelated_line_id)],
        in_app_types=["DISRUPTION", "DELAY"],
        email_types=["DISRUPTION", "DELAY"],
    )

    t0 = datetime.now(UTC)
    t_end = t0 + timedelta(hours=2)
    t_ext = t_end + timedelta(hours=3)
    related = [("LINE", line_1_id), ("STOP", stop_a_id), ("TRIP", trip_1_id)]

    stream = [
        # 1. Created
        (
            DisruptionCreatedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="CREATED",
                status="ACTIVE",
                version=1,
                title="Signal fault on Line 93A",
                description="Minor delays due to signal check",
                delay_minutes=10,
                effective_from=t0,
                effective_to=t_end,
                source="STAFF",
                entity_type="LINE",
                entity_id=line_1_id,
                line_id=line_1_id,
                line_ids=[line_1_id],
                stop_ids=[stop_a_id],
                trip_ids=[trip_1_id],
                related_entities=related,
            ),
            "corr-fr093-create",
        ),
        (
            TripDelayedV1(
                entity_id=trip_1_id,
                trip_id=uuid.UUID(trip_1_id),
                public_identifier="L93A-1200",
                disruption_id=disruption_id,
                disruption_version=1,
                operational_status="DELAYED",
                delay_minutes=10,
                effective_from=t0,
                effective_to=t_end,
                title="Trip delayed: L93A-1200 — Signal fault on Line 93A",
                line_id=line_1_id,
                stop_ids=[stop_a_id],
                related_entities=related,
            ),
            "corr-fr093-create",
        ),
        # 2. Updated (+25 min)
        (
            DisruptionUpdatedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="UPDATED",
                status="ACTIVE",
                version=2,
                title="Severe signal fault on Line 93A",
                description="Minor delays due to signal check",
                delay_minutes=25,
                effective_from=t0,
                effective_to=t_end,
                source="STAFF",
                entity_type="LINE",
                entity_id=line_1_id,
                line_id=line_1_id,
                line_ids=[line_1_id],
                stop_ids=[stop_a_id],
                trip_ids=[trip_1_id],
                related_entities=related,
            ),
            "corr-fr093-update",
        ),
        (
            TripDelayedV1(
                entity_id=trip_1_id,
                trip_id=uuid.UUID(trip_1_id),
                public_identifier="L93A-1200",
                disruption_id=disruption_id,
                disruption_version=2,
                operational_status="DELAYED",
                delay_minutes=25,
                effective_from=t0,
                effective_to=t_end,
                title="Trip delayed: L93A-1200 — Severe signal fault on Line 93A",
                line_id=line_1_id,
                stop_ids=[stop_a_id],
                related_entities=related,
            ),
            "corr-fr093-update",
        ),
        # 3. Extended (+3h)
        (
            DisruptionUpdatedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="UPDATED",
                status="ACTIVE",
                version=3,
                title="Severe signal fault on Line 93A",
                description="Minor delays due to signal check",
                delay_minutes=25,
                effective_from=t0,
                effective_to=t_ext,
                source="STAFF",
                entity_type="LINE",
                entity_id=line_1_id,
                line_id=line_1_id,
                line_ids=[line_1_id],
                stop_ids=[stop_a_id],
                trip_ids=[trip_1_id],
                related_entities=related,
            ),
            "corr-fr093-extend",
        ),
        (
            TripDelayedV1(
                entity_id=trip_1_id,
                trip_id=uuid.UUID(trip_1_id),
                public_identifier="L93A-1200",
                disruption_id=disruption_id,
                disruption_version=3,
                operational_status="DELAYED",
                delay_minutes=25,
                effective_from=t0,
                effective_to=t_ext,
                title="Trip delayed: L93A-1200 — Severe signal fault on Line 93A",
                line_id=line_1_id,
                stop_ids=[stop_a_id],
                related_entities=related,
            ),
            "corr-fr093-extend",
        ),
        # 4. Closed
        (
            DisruptionClosedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="CLOSED",
                status="CLOSED",
                version=4,
                title="Severe signal fault on Line 93A",
                description="Minor delays due to signal check",
                delay_minutes=25,
                effective_from=t0,
                effective_to=t_ext,
                closed_at=t0 + timedelta(minutes=30),
                source="STAFF",
                entity_type="LINE",
                entity_id=line_1_id,
                line_id=line_1_id,
                line_ids=[line_1_id],
                stop_ids=[stop_a_id],
                trip_ids=[trip_1_id],
                related_entities=related,
            ),
            "corr-fr093-close",
        ),
        (
            TripRestoredV1(
                entity_id=trip_1_id,
                trip_id=uuid.UUID(trip_1_id),
                public_identifier="L93A-1200",
                disruption_id=disruption_id,
                disruption_version=4,
                operational_status="ON_TIME",
                effective_from=t0,
                effective_to=t_ext,
                title="Trip restored: L93A-1200",
                line_id=line_1_id,
                stop_ids=[stop_a_id],
                related_entities=related,
            ),
            "corr-fr093-close",
        ),
    ]

    serialized_bodies: list[tuple[str, bytes]] = []
    for idx, (payload, corr_id) in enumerate(stream, start=1):
        envelope = build_core_event_envelope(
            payload,
            event_key=f"fr093:{idx}:{payload.TYPE}",
            occurred_at=t0 + timedelta(seconds=idx),
            correlation_id=corr_id,
        )
        raw = envelope.model_dump_json(by_alias=True).encode("utf-8")
        serialized_bodies.append((payload.ROUTING_KEY, raw))
        broker.publish_raw(exchange=DEFAULT_EXCHANGE, routing_key=payload.ROUTING_KEY, body=raw)

    assert len(broker.queues[DEFAULT_QUEUE]) == 8
    processed = consumer.consume_batch(max_messages=20)
    assert processed == 8
    assert len(broker.acked_tags) == 8
    assert broker.nacked_tags == []

    # Verify InboxEvent audit & correlation IDs across all 4 actions
    inbox_events = list(InboxEvent.objects.order_by("created_at", "id"))
    assert [ev.correlation_id for ev in inbox_events] == [
        "corr-fr093-create",
        "corr-fr093-create",
        "corr-fr093-update",
        "corr-fr093-update",
        "corr-fr093-extend",
        "corr-fr093-extend",
        "corr-fr093-close",
        "corr-fr093-close",
    ]

    # Line subscriber (DISRUPTION enabled on IN_APP + EMAIL) sees all 4 Disruption* lifecycle stages
    line_inbox = list(list_passenger_notifications(p_line_disruption))
    assert len(line_inbox) == 4
    assert (
        NotificationRecord.objects.filter(passenger_id=p_line_disruption, status=DeliveryStatus.DELIVERED).count() == 8
    )

    # Overlapping line+stop subscriber gets exactly 1 record per event (8 total across 8 events)
    assert list_passenger_notifications(p_stop_overlapping).count() == 8

    # Trip subscriber (DELAY only) sees TripDelayed x3 + TripRestored x1 = 4
    assert list_passenger_notifications(p_trip_delay).count() == 4

    # Unrelated subscriber receives 0 notifications
    assert list_passenger_notifications(p_unrelated).count() == 0
    assert NotificationRecord.objects.filter(passenger_id=p_unrelated).count() == 0

    # Replaying every event produces 0 additional notifications (FR-066)
    before_count = NotificationRecord.objects.count()
    for routing_key, raw in serialized_bodies:
        broker.publish_raw(exchange=DEFAULT_EXCHANGE, routing_key=routing_key, body=raw)
    assert consumer.consume_batch(max_messages=20) == 8
    assert NotificationRecord.objects.count() == before_count
