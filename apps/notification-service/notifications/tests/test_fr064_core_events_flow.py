import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from metro_common.events import (
    DisruptionClosedV1,
    DisruptionCreatedV1,
    DisruptionUpdatedV1,
    ScheduleChangedV1,
    TripCancelledV1,
    TripDelayedV1,
    TripDivertedV1,
    TripRestoredV1,
    build_core_event_envelope,
)

from inbox.selectors import list_passenger_notifications
from notifications.events.handler import handle_event_message
from notifications.models import NotificationRecord
from preferences.models import ChangeType, NotificationChannel, NotificationPreference
from subscriptions.models import EntityType, Subscription


def _setup_subscriber(
    *,
    entity_type: str,
    entity_id: str,
    enabled_change_types: list[str],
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
        enabled=True,
        enabled_change_types=enabled_change_types,
    )
    NotificationPreference.objects.create(
        passenger_id=passenger_id,
        channel=NotificationChannel.EMAIL,
        enabled=False,
        enabled_change_types=[],
    )
    return passenger_id


@pytest.mark.django_db
@pytest.mark.req("FR-064")
@pytest.mark.req("NFR-014")
def test_all_core_relevant_change_events_match_subscribers_through_notification_flow() -> None:
    """Exercise all 7 FR-064 change types end-to-end through notification-service event handling."""
    line_id = str(uuid.uuid4())
    stop_id = str(uuid.uuid4())
    trip_id = str(uuid.uuid4())
    unrelated_line_id = str(uuid.uuid4())
    disruption_id = uuid.uuid4()
    schedule_id = uuid.uuid4()

    p_line_disruption = _setup_subscriber(
        entity_type=EntityType.LINE,
        entity_id=line_id,
        enabled_change_types=[ChangeType.DISRUPTION],
    )
    p_stop_all = _setup_subscriber(
        entity_type=EntityType.STOP,
        entity_id=stop_id,
        enabled_change_types=[ChangeType.DISRUPTION, ChangeType.DELAY, ChangeType.SCHEDULE_CHANGE],
    )
    p_trip_delay_only = _setup_subscriber(
        entity_type=EntityType.TRIP,
        entity_id=trip_id,
        enabled_change_types=[ChangeType.DELAY],
    )
    p_line_schedule_only = _setup_subscriber(
        entity_type=EntityType.LINE,
        entity_id=line_id,
        enabled_change_types=[ChangeType.SCHEDULE_CHANGE],
    )
    p_unrelated = _setup_subscriber(
        entity_type=EntityType.LINE,
        entity_id=unrelated_line_id,
        enabled_change_types=[ChangeType.DISRUPTION, ChangeType.DELAY, ChangeType.SCHEDULE_CHANGE],
    )

    t0 = datetime.now(UTC)
    t_end = t0 + timedelta(hours=2)

    events_and_expectations: list[tuple[Any, set[uuid.UUID]]] = [
        # 1. Disruption created
        (
            DisruptionCreatedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="CREATED",
                status="ACTIVE",
                version=1,
                title="Signal fault on Line",
                description="Delays expected",
                delay_minutes=10,
                effective_from=t0,
                effective_to=t_end,
                source="STAFF",
                entity_type="LINE",
                entity_id=line_id,
                line_id=line_id,
                line_ids=[line_id],
                stop_ids=[stop_id],
                trip_ids=[trip_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_line_disruption, p_stop_all},
        ),
        # 2. Disruption updated
        (
            DisruptionUpdatedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="UPDATED",
                status="ACTIVE",
                version=2,
                title="Signal fault extended",
                description="Delay increased to 20 min",
                delay_minutes=20,
                effective_from=t0,
                effective_to=t_end,
                source="STAFF",
                entity_type="LINE",
                entity_id=line_id,
                line_id=line_id,
                line_ids=[line_id],
                stop_ids=[stop_id],
                trip_ids=[trip_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_line_disruption, p_stop_all},
        ),
        # 3. Disruption closed
        (
            DisruptionClosedV1(
                disruption_id=disruption_id,
                disruption_type="DELAY",
                action="CLOSED",
                status="CLOSED",
                version=3,
                title="Signal fault resolved",
                description="Normal operations resumed",
                delay_minutes=20,
                effective_from=t0,
                effective_to=t_end,
                closed_at=t0 + timedelta(minutes=30),
                source="STAFF",
                entity_type="LINE",
                entity_id=line_id,
                line_id=line_id,
                line_ids=[line_id],
                stop_ids=[stop_id],
                trip_ids=[trip_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_line_disruption, p_stop_all},
        ),
        # 4. Trip delayed
        (
            TripDelayedV1(
                entity_id=trip_id,
                trip_id=uuid.UUID(trip_id),
                public_identifier="TRIP-0900",
                disruption_id=disruption_id,
                disruption_version=1,
                operational_status="DELAYED",
                delay_minutes=10,
                effective_from=t0,
                effective_to=t_end,
                title="Trip delayed: TRIP-0900",
                line_id=line_id,
                stop_ids=[stop_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_stop_all, p_trip_delay_only},
        ),
        # 5. Trip cancelled
        (
            TripCancelledV1(
                entity_id=trip_id,
                trip_id=uuid.UUID(trip_id),
                public_identifier="TRIP-0900",
                disruption_id=uuid.uuid4(),
                disruption_version=1,
                operational_status="CANCELLED",
                effective_from=t0,
                effective_to=t_end,
                title="Trip cancelled: TRIP-0900",
                line_id=line_id,
                stop_ids=[stop_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_stop_all, p_trip_delay_only},
        ),
        # 6. Trip diverted (+ restored)
        (
            TripDivertedV1(
                entity_id=trip_id,
                trip_id=uuid.UUID(trip_id),
                public_identifier="TRIP-0900",
                disruption_id=uuid.uuid4(),
                disruption_version=1,
                operational_status="DIVERTED",
                effective_from=t0,
                effective_to=t_end,
                title="Trip diverted: TRIP-0900",
                line_id=line_id,
                stop_ids=[stop_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_stop_all, p_trip_delay_only},
        ),
        (
            TripRestoredV1(
                entity_id=trip_id,
                trip_id=uuid.UUID(trip_id),
                public_identifier="TRIP-0900",
                disruption_id=disruption_id,
                disruption_version=3,
                operational_status="ON_TIME",
                effective_from=t0,
                effective_to=t_end,
                title="Trip restored: TRIP-0900",
                line_id=line_id,
                stop_ids=[stop_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_stop_all, p_trip_delay_only},
        ),
        # 7. Schedule changed
        (
            ScheduleChangedV1(
                entity_id=line_id,
                schedule_id=schedule_id,
                action="PUBLISHED",
                status="PUBLISHED",
                revision=2,
                version=2,
                valid_from=date(2026, 6, 1),
                valid_to=date(2026, 6, 30),
                title="Schedule published: Summer Timetable",
                description="Schedule 'Summer Timetable' revision 2 was published.",
                line_id=line_id,
                stop_ids=[stop_id],
                trip_ids=[trip_id],
                related_entities=[("LINE", line_id), ("STOP", stop_id), ("TRIP", trip_id)],
            ),
            {p_stop_all, p_line_schedule_only},
        ),
    ]

    delivered_envelopes = []
    # Reverse business-version order from the outset; historical alerts are not a current-state projection.
    for idx, (payload_model, expected_recipients) in reversed(list(enumerate(events_and_expectations, start=1))):
        envelope = build_core_event_envelope(
            payload_model,
            event_key=f"flow-test:{idx}:{payload_model.TYPE}",
            occurred_at=t0 + timedelta(seconds=idx),
            correlation_id=f"corr-flow-{idx}",
        )
        message = envelope.model_dump(mode="json", by_alias=True)
        delivered_envelopes.append(message)
        ok, status, records = handle_event_message(message)
        assert ok is True
        assert status == "processed"
        delivered_passengers = {record.passenger_id for record in records}
        assert delivered_passengers == expected_recipients

    for message in reversed(delivered_envelopes):
        assert handle_event_message(message) == (True, "already_processed", [])

    assert list_passenger_notifications(p_line_disruption).count() == 3
    assert list_passenger_notifications(p_stop_all).count() == len(events_and_expectations)
    assert list_passenger_notifications(p_trip_delay_only).count() == 4
    assert list_passenger_notifications(p_line_schedule_only).count() == 1
    assert list_passenger_notifications(p_unrelated).count() == 0
    assert NotificationRecord.objects.filter(passenger_id=p_unrelated).count() == 0
