"""End-to-end tests for FR-069 staff change notifications in notification-service."""

import fnmatch
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from metro_common.events import (
    DisruptionCreatedV1,
    NetworkChangedV1,
    ScheduleChangedV1,
    TripDelayedV1,
    build_core_event_envelope,
)

from inbox.models import InboxEvent
from inbox.selectors import list_passenger_notifications
from notifications.events.consumer import DEFAULT_EXCHANGE, NotificationEventConsumer
from notifications.models import DeliveryStatus, NotificationRecord
from preferences.models import NotificationChannel, NotificationPreference
from subscriptions.models import Subscription


class _TopicBrokerChannel:
    """In-memory topic broker routing core.# messages into the notification consumer queue."""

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


def _create_subscriber(
    *,
    entity_type: str,
    entity_id: str,
    in_app_types: list[str],
    email_types: list[str] | None = None,
) -> uuid.UUID:
    passenger_id = uuid.uuid4()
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
    email_list = email_types or []
    NotificationPreference.objects.create(
        passenger_id=passenger_id,
        channel=NotificationChannel.EMAIL,
        enabled=bool(email_list),
        enabled_change_types=email_list,
    )
    return passenger_id


@pytest.mark.django_db
@pytest.mark.req("FR-069", "FR-063")
def test_staff_network_schedule_and_disruption_changes_notify_affected_and_exclude_unrelated() -> None:
    """Verify affected subscribers receive notifications for staff edits while unrelated passengers get none."""
    broker = _TopicBrokerChannel()
    consumer = NotificationEventConsumer(channel=broker, raise_on_error=True)
    consumer.setup_topology()

    line_id = str(uuid.uuid4())
    stop_a_id = str(uuid.uuid4())
    stop_b_id = str(uuid.uuid4())
    trip_id = str(uuid.uuid4())
    unrelated_line_id = str(uuid.uuid4())
    unrelated_stop_id = str(uuid.uuid4())
    schedule_id = uuid.uuid4()
    disruption_id = uuid.uuid4()

    p_line = _create_subscriber(
        entity_type="LINE",
        entity_id=line_id,
        in_app_types=["DISRUPTION", "DELAY", "SCHEDULE_CHANGE"],
    )
    p_stop = _create_subscriber(
        entity_type="STOP",
        entity_id=stop_a_id,
        in_app_types=["SCHEDULE_CHANGE"],
    )
    p_trip = _create_subscriber(
        entity_type="TRIP",
        entity_id=trip_id,
        in_app_types=["SCHEDULE_CHANGE", "DELAY"],
    )
    p_unrelated = _create_subscriber(
        entity_type="LINE",
        entity_id=unrelated_line_id,
        in_app_types=["DISRUPTION", "DELAY", "SCHEDULE_CHANGE"],
        email_types=["DISRUPTION", "DELAY", "SCHEDULE_CHANGE"],
    )
    p_unrelated_stop = _create_subscriber(
        entity_type="STOP",
        entity_id=unrelated_stop_id,
        in_app_types=["DISRUPTION", "DELAY", "SCHEDULE_CHANGE"],
    )

    now = datetime.now(UTC)
    events = [
        NetworkChangedV1(
            entity_type="STOP",
            entity_id=stop_a_id,
            action="UPDATED",
            status="ACTIVE",
            version=2,
            title="Stop updated: SA — Central Terminal",
            description="Stop SA (Central Terminal) was updated.",
            line_id=line_id,
            line_ids=[line_id],
            stop_ids=[stop_a_id],
            trip_ids=[trip_id],
            related_entities=[("STOP", stop_a_id), ("LINE", line_id), ("TRIP", trip_id)],
        ),
        NetworkChangedV1(
            entity_type="LINE",
            entity_id=line_id,
            action="PATTERN_UPDATED",
            status="ACTIVE",
            version=2,
            title="Route pattern updated: L1 (Outbound rev 2)",
            description="Published route pattern for line L1 was updated.",
            line_id=line_id,
            line_ids=[line_id],
            stop_ids=[stop_a_id, stop_b_id],
            trip_ids=[trip_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("STOP", stop_b_id), ("TRIP", trip_id)],
        ),
        ScheduleChangedV1(
            entity_id=line_id,
            schedule_id=schedule_id,
            action="PUBLISHED",
            status="PUBLISHED",
            revision=2,
            version=2,
            title="Schedule published: Weekday Timetable (rev 2)",
            description="Schedule 'Weekday Timetable' revision 2 was published.",
            line_id=line_id,
            stop_ids=[stop_a_id, stop_b_id],
            trip_ids=[trip_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("STOP", stop_b_id), ("TRIP", trip_id)],
        ),
        DisruptionCreatedV1(
            disruption_id=disruption_id,
            disruption_type="DELAY",
            action="CREATED",
            status="ACTIVE",
            version=1,
            title="Bridge maintenance",
            description="Minor delays expected",
            delay_minutes=8,
            effective_from=now,
            effective_to=now + timedelta(hours=2),
            source="STAFF",
            entity_type="LINE",
            entity_id=line_id,
            line_id=line_id,
            line_ids=[line_id],
            stop_ids=[stop_a_id],
            trip_ids=[trip_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("TRIP", trip_id)],
        ),
        TripDelayedV1(
            entity_id=trip_id,
            trip_id=uuid.UUID(trip_id),
            public_identifier="L1-100",
            disruption_id=disruption_id,
            disruption_version=1,
            operational_status="DELAYED",
            delay_minutes=8,
            effective_from=now,
            effective_to=now + timedelta(hours=2),
            title="Trip delayed: L1-100 — Bridge maintenance",
            line_id=line_id,
            stop_ids=[stop_a_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("TRIP", trip_id)],
        ),
    ]

    first_envelope = None
    for idx, payload in enumerate(events):
        envelope = build_core_event_envelope(
            payload,
            event_key=f"fr069-test:{idx}:{uuid.uuid4()}",
            occurred_at=now,
            correlation_id=f"corr-fr069-{idx}",
        )
        if first_envelope is None:
            first_envelope = envelope
        broker.publish_raw(
            exchange=DEFAULT_EXCHANGE,
            routing_key=payload.ROUTING_KEY,
            body=envelope.model_dump_json(by_alias=True).encode("utf-8"),
        )

    assert consumer.consume_batch(max_messages=20) == len(events)
    assert len(broker.acked_tags) == len(events)
    assert broker.nacked_tags == []

    # Affected subscribers received their matching notifications
    line_titles = [n.title for n in list_passenger_notifications(p_line)]
    assert len(line_titles) == 5
    assert "Stop updated: SA — Central Terminal" in line_titles
    assert "Route pattern updated: L1 (Outbound rev 2)" in line_titles
    assert "Schedule published: Weekday Timetable (rev 2)" in line_titles
    assert "Bridge maintenance" in line_titles

    stop_titles = [n.title for n in list_passenger_notifications(p_stop)]
    assert len(stop_titles) == 3

    trip_titles = [n.title for n in list_passenger_notifications(p_trip)]
    assert len(trip_titles) == 4
    assert "Trip delayed: L1-100 — Bridge maintenance" in trip_titles

    # Unrelated passengers received zero notifications
    assert list_passenger_notifications(p_unrelated).count() == 0
    assert list_passenger_notifications(p_unrelated_stop).count() == 0
    assert NotificationRecord.objects.filter(passenger_id__in=[p_unrelated, p_unrelated_stop]).count() == 0
    assert (
        NotificationRecord.objects.filter(
            passenger_id__in=[p_line, p_stop, p_trip],
            status=DeliveryStatus.DELIVERED,
        ).count()
        == 12
    )

    # Replay of an already-processed envelope does not duplicate notifications
    assert first_envelope is not None
    broker.publish_raw(
        exchange=DEFAULT_EXCHANGE,
        routing_key=events[0].ROUTING_KEY,
        body=first_envelope.model_dump_json(by_alias=True).encode("utf-8"),
    )
    assert consumer.consume_batch(max_messages=10) == 1
    assert list_passenger_notifications(p_line).count() == 5
    assert InboxEvent.objects.count() == len(events)


@pytest.mark.django_db
@pytest.mark.req("FR-075", "FR-069")
def test_subscriptions_stay_preserved_and_receive_notifications_across_retirements() -> None:
    """Verify staff edits, supersessions, and deactivations preserve active subscriptions and notify affected users."""
    broker = _TopicBrokerChannel()
    consumer = NotificationEventConsumer(channel=broker, raise_on_error=True)
    consumer.setup_topology()

    line_id = str(uuid.uuid4())
    stop_a_id = str(uuid.uuid4())
    stop_b_id = str(uuid.uuid4())
    stop_c_id = str(uuid.uuid4())
    trip_v1_id = str(uuid.uuid4())
    trip_v2_id = str(uuid.uuid4())
    sched_v1_id = uuid.uuid4()
    sched_v2_id = uuid.uuid4()

    p_line = _create_subscriber(
        entity_type="LINE",
        entity_id=line_id,
        in_app_types=["SCHEDULE_CHANGE"],
    )
    p_stop_b = _create_subscriber(
        entity_type="STOP",
        entity_id=stop_b_id,
        in_app_types=["SCHEDULE_CHANGE"],
    )
    p_trip_v1 = _create_subscriber(
        entity_type="TRIP",
        entity_id=trip_v1_id,
        in_app_types=["SCHEDULE_CHANGE"],
    )
    p_unrelated = _create_subscriber(
        entity_type="LINE",
        entity_id=str(uuid.uuid4()),
        in_app_types=["DISRUPTION", "DELAY", "SCHEDULE_CHANGE"],
    )

    now = datetime.now(UTC)
    staff_lifecycle_events = [
        NetworkChangedV1(
            entity_type="LINE",
            entity_id=line_id,
            action="PATTERN_UPDATED",
            status="ACTIVE",
            version=2,
            title="Route pattern updated: L75 (Outbound rev 2)",
            description="Pattern rev 2 replaced stop B with stop C.",
            line_id=line_id,
            line_ids=[line_id],
            stop_ids=[stop_a_id, stop_b_id, stop_c_id],
            trip_ids=[trip_v1_id],
            related_entities=[
                ("LINE", line_id),
                ("STOP", stop_a_id),
                ("STOP", stop_b_id),
                ("STOP", stop_c_id),
                ("TRIP", trip_v1_id),
            ],
        ),
        NetworkChangedV1(
            entity_type="STOP",
            entity_id=stop_b_id,
            action="DEACTIVATED",
            status="INACTIVE",
            version=2,
            title="Stop deactivated: S75B — Old Stop B",
            description="Stop S75B was deactivated.",
            line_id=line_id,
            line_ids=[line_id],
            stop_ids=[stop_b_id],
            trip_ids=[trip_v1_id],
            related_entities=[("STOP", stop_b_id), ("LINE", line_id), ("TRIP", trip_v1_id)],
        ),
        ScheduleChangedV1(
            entity_id=line_id,
            schedule_id=sched_v1_id,
            action="SUPERSEDED",
            status="RETIRED",
            revision=1,
            version=3,
            title="Schedule superseded: Timetable 75 (rev 1)",
            description="Schedule revision 1 was superseded.",
            line_id=line_id,
            stop_ids=[stop_a_id, stop_b_id],
            trip_ids=[trip_v1_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("STOP", stop_b_id), ("TRIP", trip_v1_id)],
        ),
        ScheduleChangedV1(
            entity_id=line_id,
            schedule_id=sched_v2_id,
            action="PUBLISHED",
            status="PUBLISHED",
            revision=2,
            version=2,
            title="Schedule published: Timetable 75 (rev 2)",
            description="Schedule revision 2 was published.",
            line_id=line_id,
            stop_ids=[stop_a_id, stop_c_id],
            trip_ids=[trip_v2_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("STOP", stop_c_id), ("TRIP", trip_v2_id)],
        ),
        NetworkChangedV1(
            entity_type="LINE",
            entity_id=line_id,
            action="DEACTIVATED",
            status="INACTIVE",
            version=3,
            title="Line deactivated: L75",
            description="Line L75 was deactivated.",
            line_id=line_id,
            line_ids=[line_id],
            stop_ids=[stop_a_id, stop_c_id],
            trip_ids=[trip_v2_id],
            related_entities=[("LINE", line_id), ("STOP", stop_a_id), ("STOP", stop_c_id), ("TRIP", trip_v2_id)],
        ),
    ]

    for idx, payload in enumerate(staff_lifecycle_events):
        envelope = build_core_event_envelope(
            payload,
            event_key=f"fr075-test:{idx}:{uuid.uuid4()}",
            occurred_at=now,
            correlation_id=f"corr-fr075-{idx}",
        )
        broker.publish_raw(
            exchange=DEFAULT_EXCHANGE,
            routing_key=payload.ROUTING_KEY,
            body=envelope.model_dump_json(by_alias=True).encode("utf-8"),
        )

    assert consumer.consume_batch(max_messages=20) == len(staff_lifecycle_events)
    assert broker.nacked_tags == []

    # Existing passenger subscriptions remain active and uncorrupted after edits/deactivations.
    for passenger_id in (p_line, p_stop_b, p_trip_v1):
        sub = Subscription.objects.get(passenger_id=passenger_id)
        assert sub.active is True
        assert sub.cancelled_at is None

    assert list_passenger_notifications(p_line).count() == 5
    assert list_passenger_notifications(p_stop_b).count() == 3
    assert list_passenger_notifications(p_trip_v1).count() == 3
    assert list_passenger_notifications(p_unrelated).count() == 0
