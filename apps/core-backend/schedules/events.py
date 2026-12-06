"""Schedule domain event builders and outbox emission (FR-064, conventions.md)."""

from datetime import datetime
from uuid import UUID

from metro_common.correlation import get_correlation_id
from metro_common.events import ScheduleChangedV1, build_core_event_envelope

from network.models import PatternStop, RoutePattern
from outbox.services import enqueue
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant, StopTime


def _collect_schedule_targets(schedule: Schedule) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Collect deduplicated affected stop and trip identifiers for a schedule revision."""
    trips = list(
        ScheduledTrip.objects.filter(
            variant__schedule=schedule,
            variant__status=ScheduleVariant.Status.ACTIVE,
            status=ScheduledTrip.Status.ACTIVE,
        )
        .prefetch_related("stop_times__pattern_stop")
        .order_by("id")
    )
    trip_ids: list[str] = []
    stop_id_set: set[UUID] = set()
    for trip in trips:
        trip_ids.append(str(trip.id))
        for stop_time in StopTime.objects.filter(scheduled_trip=trip).select_related("pattern_stop"):
            stop_id_set.add(stop_time.pattern_stop.stop_id)

    if not stop_id_set:
        pattern_stop_ids = PatternStop.objects.filter(
            pattern__line_id=schedule.line_id,
            pattern__status=RoutePattern.Status.PUBLISHED,
        ).values_list("stop_id", flat=True)
        stop_id_set.update(pattern_stop_ids)

    stop_ids = sorted(str(stop_id) for stop_id in stop_id_set)
    related_entities: list[tuple[str, str]] = [("LINE", str(schedule.line_id))]
    related_entities.extend(("STOP", stop_id) for stop_id in stop_ids)
    related_entities.extend(("TRIP", trip_id) for trip_id in trip_ids)
    return stop_ids, trip_ids, related_entities


def emit_schedule_changed(
    schedule: Schedule,
    *,
    action: str,
    occurred_at: datetime,
    event_key_suffix: str = "",
) -> None:
    """Enqueue a ScheduleChanged v1 event carrying affected line, stop, and trip targets (FR-064, FR-069)."""
    stop_ids, trip_ids, related_entities = _collect_schedule_targets(schedule)
    line_id_str = str(schedule.line_id)
    action_label = action.lower()
    event_key = f"ScheduleChanged:{schedule.id}:v{schedule.version}:{action}"
    if event_key_suffix:
        event_key = f"{event_key}:{event_key_suffix}"
    payload = ScheduleChangedV1(
        entity_id=line_id_str,
        schedule_id=schedule.id,
        action=action,
        status=schedule.status,
        revision=schedule.revision,
        version=schedule.version,
        valid_from=schedule.valid_from,
        valid_to=schedule.valid_to,
        title=f"Schedule {action_label}: {schedule.name} (rev {schedule.revision})",
        description=f"Schedule '{schedule.name}' revision {schedule.revision} was {action_label}.",
        line_id=line_id_str,
        stop_ids=stop_ids,
        trip_ids=trip_ids,
        related_entities=related_entities,
    )
    envelope = build_core_event_envelope(
        payload,
        event_key=event_key,
        occurred_at=occurred_at,
        correlation_id=get_correlation_id() or "",
    )
    enqueue(envelope=envelope, routing_key=payload.ROUTING_KEY)
