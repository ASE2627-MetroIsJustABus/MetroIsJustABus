"""Network domain event builders and outbox emission (FR-069, conventions.md)."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from metro_common.correlation import get_correlation_id
from metro_common.events import NetworkChangedV1, build_core_event_envelope

from network.models import Line, PatternStop, RoutePattern, Stop
from outbox.services import enqueue
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant, StopTime


def _published_line_targets(
    line: Line,
    *,
    extra_stop_ids: Sequence[UUID] = (),
) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Collect deduplicated affected stop and active trip IDs for an active line."""
    stop_id_set = set(
        PatternStop.objects.filter(
            pattern__line=line,
            pattern__status=RoutePattern.Status.PUBLISHED,
        ).values_list("stop_id", flat=True)
    )
    trip_id_set = set(
        ScheduledTrip.objects.filter(
            variant__schedule__line=line,
            variant__schedule__status=Schedule.Status.PUBLISHED,
            variant__status=ScheduleVariant.Status.ACTIVE,
            status=ScheduledTrip.Status.ACTIVE,
        ).values_list("id", flat=True)
    )
    if trip_id_set:
        stop_id_set.update(
            StopTime.objects.filter(scheduled_trip_id__in=trip_id_set).values_list(
                "pattern_stop__stop_id",
                flat=True,
            )
        )
    stop_id_set.update(extra_stop_ids)

    stop_ids = sorted(str(stop_id) for stop_id in stop_id_set)
    trip_ids = sorted(str(trip_id) for trip_id in trip_id_set)
    related_entities: list[tuple[str, str]] = [("LINE", str(line.id))]
    related_entities.extend(("STOP", stop_id) for stop_id in stop_ids)
    related_entities.extend(("TRIP", trip_id) for trip_id in trip_ids)
    return stop_ids, trip_ids, related_entities


def _published_stop_targets(stop: Stop) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Collect active lines and published trips referencing the given stop."""
    line_id_set = set(
        PatternStop.objects.filter(
            stop=stop,
            pattern__status=RoutePattern.Status.PUBLISHED,
            pattern__line__status=Line.Status.ACTIVE,
        ).values_list("pattern__line_id", flat=True)
    )
    published_stop_times = StopTime.objects.filter(
        pattern_stop__stop=stop,
        scheduled_trip__status=ScheduledTrip.Status.ACTIVE,
        scheduled_trip__variant__status=ScheduleVariant.Status.ACTIVE,
        scheduled_trip__variant__schedule__status=Schedule.Status.PUBLISHED,
    )
    trip_id_set = set(published_stop_times.values_list("scheduled_trip_id", flat=True))
    line_id_set.update(
        published_stop_times.filter(
            scheduled_trip__variant__schedule__line__status=Line.Status.ACTIVE,
        ).values_list("scheduled_trip__variant__schedule__line_id", flat=True)
    )

    line_ids = sorted(str(line_id) for line_id in line_id_set)
    trip_ids = sorted(str(trip_id) for trip_id in trip_id_set)
    related_entities: list[tuple[str, str]] = [("STOP", str(stop.id))]
    related_entities.extend(("LINE", line_id) for line_id in line_ids)
    related_entities.extend(("TRIP", trip_id) for trip_id in trip_ids)
    return line_ids, trip_ids, related_entities


def emit_line_changed(
    line: Line,
    *,
    action: str,
    occurred_at: datetime,
    extra_stop_ids: Sequence[UUID] = (),
    pattern_revision: int | None = None,
    direction_label: str = "",
) -> None:
    """Enqueue a NetworkChanged v1 event for a passenger-visible line or route-pattern change (FR-069)."""
    stop_ids, trip_ids, related_entities = _published_line_targets(line, extra_stop_ids=extra_stop_ids)
    line_id_str = str(line.id)
    if pattern_revision is not None:
        title = f"Route pattern updated: {line.code} ({direction_label} rev {pattern_revision})"
        description = f"Published route pattern for line {line.code} ({line.name}) was updated."
        event_key = f"NetworkChanged:LINE:{line.id}:pattern:{direction_label}:rev{pattern_revision}"
        version = pattern_revision
    else:
        action_label = action.lower()
        title = f"Line {action_label}: {line.code} — {line.name}"
        description = f"Line {line.code} ({line.name}) was {action_label}."
        event_key = f"NetworkChanged:LINE:{line.id}:v{line.version}:{action}"
        version = line.version

    payload = NetworkChangedV1(
        entity_type="LINE",
        entity_id=line_id_str,
        action=action,
        status=line.status,
        version=version,
        title=title,
        description=description,
        line_id=line_id_str,
        line_ids=[line_id_str],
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


def emit_stop_changed(
    stop: Stop,
    *,
    action: str,
    occurred_at: datetime,
) -> None:
    """Enqueue a NetworkChanged v1 event for a passenger-visible stop change (FR-069)."""
    line_ids, trip_ids, related_entities = _published_stop_targets(stop)
    stop_id_str = str(stop.id)
    action_label = action.lower()
    payload = NetworkChangedV1(
        entity_type="STOP",
        entity_id=stop_id_str,
        action=action,
        status=stop.status,
        version=stop.version,
        title=f"Stop {action_label}: {stop.code} — {stop.name}",
        description=f"Stop {stop.code} ({stop.name}) was {action_label}.",
        line_id=line_ids[0] if len(line_ids) == 1 else "",
        line_ids=line_ids,
        stop_ids=[stop_id_str],
        trip_ids=trip_ids,
        related_entities=related_entities,
    )
    envelope = build_core_event_envelope(
        payload,
        event_key=f"NetworkChanged:STOP:{stop.id}:v{stop.version}:{action}",
        occurred_at=occurred_at,
        correlation_id=get_correlation_id() or "",
    )
    enqueue(envelope=envelope, routing_key=payload.ROUTING_KEY)
