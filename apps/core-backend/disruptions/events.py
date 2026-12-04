"""Disruption and trip operational event builders and outbox emission (FR-064, ADR A-02)."""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Q
from metro_common.correlation import get_correlation_id
from metro_common.events import (
    DisruptionClosedV1,
    DisruptionCreatedV1,
    DisruptionEventV1,
    DisruptionUpdatedV1,
    TripCancelledV1,
    TripDelayedV1,
    TripDivertedV1,
    TripEventV1,
    TripRestoredV1,
    build_core_event_envelope,
)

from disruptions.models import Disruption, DisruptionScope
from disruptions.selectors import _disruption_overlaps_window, list_disruptions, resolve_trip_operational_state
from network.models import PatternStop, RoutePattern
from outbox.services import enqueue
from schedules.models import Holiday, Schedule, ScheduledTrip, ScheduleVariant, TripOperationalStatus
from schedules.selectors import materialize_service_instant, schedule_covers_date

_DISRUPTION_EVENT_CLASSES: dict[str, type[DisruptionEventV1]] = {
    "CREATED": DisruptionCreatedV1,
    "UPDATED": DisruptionUpdatedV1,
    "CLOSED": DisruptionClosedV1,
}

_TRIP_EVENT_MAP: dict[str, tuple[type[TripEventV1], str]] = {
    "DELAY": (TripDelayedV1, "DELAYED"),
    "CANCELLATION": (TripCancelledV1, "CANCELLED"),
    "DIVERSION": (TripDivertedV1, "DIVERTED"),
}

_STATUS_TO_EVENT_CLASS: dict[str, type[TripEventV1]] = {
    "DELAYED": TripDelayedV1,
    "CANCELLED": TripCancelledV1,
    "DIVERTED": TripDivertedV1,
    "ON_TIME": TripRestoredV1,
}


def _variant_applies_on_date(variant: ScheduleVariant, service_date: date, active_holidays: set[date]) -> bool:
    """Return True if an active variant operates on service_date per A-01 rules."""
    if variant.condition_type == ScheduleVariant.ConditionType.SPECIAL_DATE:
        return bool(
            variant.start_date is not None
            and variant.end_date is not None
            and variant.start_date <= service_date <= variant.end_date
        )
    if variant.condition_type == ScheduleVariant.ConditionType.HOLIDAY:
        explicit = {date.fromisoformat(value) for value in variant.holiday_dates}
        return service_date in active_holidays or service_date in explicit
    return service_date.isoweekday() in variant.weekdays


def _trip_window_for_date(trip: ScheduledTrip, service_date: date) -> tuple[datetime, datetime]:
    """Return UTC [start, end) window of trip materialized on service_date."""
    start_utc, _, _ = materialize_service_instant(service_date, trip.start_time, 0)
    max_offset = max((st.departure_offset_minutes for st in trip.stop_times.all()), default=0)
    end_utc, _, _ = materialize_service_instant(service_date, trip.start_time, max_offset)
    return (start_utc, end_utc)


def _trip_overlaps_disruption(
    trip: ScheduledTrip,
    disruption: Disruption,
    *,
    active_holidays: set[date],
    local_tz: ZoneInfo,
) -> bool:
    """Return True if a published trip's schedule/variant and operating window intersect the disruption."""
    schedule = trip.variant.schedule
    start_local = disruption.effective_from.astimezone(local_tz).date()
    if schedule.valid_to is not None and schedule.valid_to < start_local:
        return False

    if disruption.effective_to is None:
        return True

    end_local = disruption.effective_to.astimezone(local_tz).date()
    if schedule.valid_from is not None and schedule.valid_from > end_local:
        return False

    if (end_local - start_local).days > 6:
        return True

    candidate = start_local - timedelta(days=1)
    while candidate <= end_local:
        if schedule_covers_date(schedule, candidate) and _variant_applies_on_date(
            trip.variant,
            candidate,
            active_holidays,
        ):
            win_start, win_end = _trip_window_for_date(trip, candidate)
            if _disruption_overlaps_window(disruption, window_start=win_start, window_end=win_end):
                return True
        candidate += timedelta(days=1)
    return False


def _load_trips_by_id(trip_ids: Sequence[UUID]) -> dict[UUID, ScheduledTrip]:
    if not trip_ids:
        return {}
    trips = (
        ScheduledTrip.objects.filter(id__in=list(trip_ids))
        .select_related("pattern", "variant__schedule")
        .prefetch_related("stop_times__pattern_stop")
    )
    return {trip.id: trip for trip in trips}


def collect_impacted_trips(
    disruption: Disruption,
    *,
    line_ids: Sequence[UUID],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
) -> dict[UUID, ScheduledTrip | None]:
    """Return mapping of impacted trip_id -> ScheduledTrip (or None for unlinked external trip UUIDs)."""
    impacted: dict[UUID, ScheduledTrip | None] = {trip_id: None for trip_id in trip_ids}
    loaded_explicit = _load_trips_by_id(trip_ids)
    for trip_id, trip in loaded_explicit.items():
        impacted[trip_id] = trip

    if not line_ids and not stop_ids:
        return impacted

    scope_filter = Q()
    if line_ids:
        scope_filter |= Q(pattern__line_id__in=list(line_ids))
    if stop_ids:
        scope_filter |= Q(stop_times__pattern_stop__stop_id__in=list(stop_ids))

    candidates = (
        ScheduledTrip.objects.filter(
            status=ScheduledTrip.Status.ACTIVE,
            variant__status=ScheduleVariant.Status.ACTIVE,
            variant__schedule__status=Schedule.Status.PUBLISHED,
        )
        .filter(scope_filter)
        .select_related("pattern", "variant__schedule")
        .prefetch_related("stop_times__pattern_stop")
        .distinct()
        .order_by("id")
    )
    if not candidates:
        return impacted

    local_tz = ZoneInfo(settings.OPERATING_TIMEZONE)
    active_holidays = set(Holiday.objects.filter(status=Holiday.Status.ACTIVE).values_list("service_date", flat=True))
    for trip in candidates:
        if _trip_overlaps_disruption(trip, disruption, active_holidays=active_holidays, local_tz=local_tz):
            impacted[trip.id] = trip
    return impacted


def _build_related_entities(
    *,
    line_ids: Sequence[str],
    stop_ids: Sequence[str],
    trip_ids: Sequence[str],
) -> list[tuple[str, str]]:
    entities: list[tuple[str, str]] = []
    entities.extend(("LINE", lid) for lid in line_ids)
    entities.extend(("STOP", sid) for sid in stop_ids)
    entities.extend(("TRIP", tid) for tid in trip_ids)
    return list(dict.fromkeys(entities))


def _resolve_disruption_targets(
    *,
    line_ids: Sequence[UUID],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
    trips_by_id: dict[UUID, ScheduledTrip | None],
) -> tuple[str, str, list[str], list[str], list[str], list[tuple[str, str]]]:
    """Expand disruption targets with line pattern stops and linked trip lines/stops."""
    all_lines: set[UUID] = set(line_ids)
    all_stops: set[UUID] = set(stop_ids)
    all_trips: set[UUID] = set(trip_ids) | set(trips_by_id.keys())

    for trip in trips_by_id.values():
        if trip is None:
            continue
        all_lines.add(trip.pattern.line_id)
        for stop_time in trip.stop_times.all():
            all_stops.add(stop_time.pattern_stop.stop_id)

    if line_ids:
        all_stops.update(
            PatternStop.objects.filter(
                pattern__line_id__in=list(line_ids),
                pattern__status=RoutePattern.Status.PUBLISHED,
            ).values_list("stop_id", flat=True)
        )
    if stop_ids:
        all_lines.update(
            PatternStop.objects.filter(
                stop_id__in=list(stop_ids),
                pattern__status=RoutePattern.Status.PUBLISHED,
            ).values_list("pattern__line_id", flat=True)
        )

    line_strs = sorted(str(lid) for lid in all_lines)
    stop_strs = sorted(str(sid) for sid in all_stops)
    trip_strs = sorted(str(tid) for tid in all_trips)

    if line_ids:
        primary_type, primary_id = "LINE", str(line_ids[0])
    elif stop_ids:
        primary_type, primary_id = "STOP", str(stop_ids[0])
    elif trip_ids:
        primary_type, primary_id = "TRIP", str(trip_ids[0])
    elif line_strs:
        primary_type, primary_id = "LINE", line_strs[0]
    else:
        primary_type, primary_id = "LINE", "NETWORK"

    related = _build_related_entities(line_ids=line_strs, stop_ids=stop_strs, trip_ids=trip_strs)
    return primary_type, primary_id, line_strs, stop_strs, trip_strs, related


def _trip_event_targets(
    trip_id: UUID,
    trip: ScheduledTrip | None,
    *,
    fallback_line_ids: Sequence[str],
    fallback_stop_ids: Sequence[str],
) -> tuple[str, str, list[str], list[tuple[str, str]]]:
    if trip is not None:
        line_id = str(trip.pattern.line_id)
        stop_ids = sorted({str(st.pattern_stop.stop_id) for st in trip.stop_times.all()})
        public_id = trip.public_identifier
    else:
        line_id = fallback_line_ids[0] if len(fallback_line_ids) == 1 else ""
        stop_ids = list(fallback_stop_ids)
        public_id = ""
    related = _build_related_entities(
        line_ids=[line_id] if line_id else [],
        stop_ids=stop_ids,
        trip_ids=[str(trip_id)],
    )
    return public_id, line_id, stop_ids, related


def _emit_trip_operational_event(
    *,
    event_cls: type[TripEventV1],
    operational_status: str,
    delay_minutes: int | None,
    trip_id: UUID,
    trip: ScheduledTrip | None,
    disruption: Disruption,
    occurred_at: datetime,
    correlation_id: str,
    fallback_line_ids: Sequence[str],
    fallback_stop_ids: Sequence[str],
) -> None:
    public_id, line_id, stop_ids, related = _trip_event_targets(
        trip_id,
        trip,
        fallback_line_ids=fallback_line_ids,
        fallback_stop_ids=fallback_stop_ids,
    )
    label = public_id or str(trip_id)
    if operational_status == TripOperationalStatus.ON_TIME:
        title = f"Trip restored: {label}"
        description = f"Disruption ended: {disruption.title}"
    else:
        status_label = operational_status.lower()
        title = f"Trip {status_label}: {label} — {disruption.title}"
        description = disruption.description or disruption.title

    payload = event_cls(
        entity_id=str(trip_id),
        trip_id=trip_id,
        public_identifier=public_id,
        disruption_id=disruption.id,
        disruption_version=disruption.version,
        operational_status=operational_status,
        delay_minutes=delay_minutes if operational_status == TripOperationalStatus.DELAYED else None,
        effective_from=disruption.effective_from,
        effective_to=disruption.effective_to,
        title=title,
        description=description,
        line_id=line_id,
        stop_ids=stop_ids,
        related_entities=related,
    )
    envelope = build_core_event_envelope(
        payload,
        event_key=f"{payload.TYPE}:{disruption.id}:v{disruption.version}:trip:{trip_id}",
        occurred_at=occurred_at,
        correlation_id=correlation_id,
    )
    enqueue(envelope=envelope, routing_key=payload.ROUTING_KEY)


def _resolve_remaining_trip_state(
    trip_id: UUID,
    trip: ScheduledTrip | None,
    *,
    disruption: Disruption,
) -> tuple[str, int | None]:
    """Determine a trip's remaining operational status from other non-closed disruptions."""
    if trip is None:
        other_trips = list(
            Disruption.objects.filter(
                scopes__target_type=DisruptionScope.TargetType.TRIP,
                scopes__trip_id=trip_id,
            )
            .exclude(id=disruption.id)
            .exclude(status=Disruption.Status.CLOSED)
            .prefetch_related("scopes")
        )
        return resolve_trip_operational_state(
            other_trips,
            line_id=trip_id,
            trip_id=trip_id,
            stop_ids=(),
            window_start=disruption.effective_from,
            window_end=disruption.effective_to or disruption.effective_from,
        )

    other_disruptions = list(
        list_disruptions(
            include_closed=False,
            period_from=disruption.effective_from,
            period_to=disruption.effective_to,
        )
    )
    other_disruptions = [item for item in other_disruptions if item.id != disruption.id]
    stop_ids = {st.pattern_stop.stop_id for st in trip.stop_times.all()}
    return resolve_trip_operational_state(
        other_disruptions,
        line_id=trip.pattern.line_id,
        trip_id=trip_id,
        stop_ids=stop_ids,
        window_start=disruption.effective_from,
        window_end=disruption.effective_to or disruption.effective_from,
    )


def emit_disruption_events(
    disruption: Disruption,
    *,
    action: str,
    occurred_at: datetime,
    correlation_id: str,
    line_ids: Sequence[UUID],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
    previous_type: str | None = None,
    previous_trips: dict[UUID, ScheduledTrip | None] | None = None,
    previous_line_ids: Sequence[UUID] = (),
    previous_stop_ids: Sequence[UUID] = (),
) -> None:
    """Enqueue Disruption* and impacted Trip* events atomically with disruption state changes (FR-064)."""
    effective_correlation_id = correlation_id or get_correlation_id() or ""
    event_cls = _DISRUPTION_EVENT_CLASSES[action]

    current_trips = (
        {}
        if action == "CLOSED"
        else collect_impacted_trips(disruption, line_ids=line_ids, stop_ids=stop_ids, trip_ids=trip_ids)
    )
    merged_trips: dict[UUID, ScheduledTrip | None] = dict(previous_trips or {})
    merged_trips.update(current_trips)

    all_line_ids = list(dict.fromkeys((*line_ids, *previous_line_ids)))
    all_stop_ids = list(dict.fromkeys((*stop_ids, *previous_stop_ids)))
    all_explicit_trip_ids = list(dict.fromkeys((*trip_ids, *(previous_trips or {}).keys())))

    primary_type, primary_id, line_strs, stop_strs, trip_strs, related = _resolve_disruption_targets(
        line_ids=all_line_ids,
        stop_ids=all_stop_ids,
        trip_ids=all_explicit_trip_ids,
        trips_by_id=merged_trips,
    )

    disruption_payload = event_cls(
        disruption_id=disruption.id,
        disruption_type=disruption.disruption_type,
        action=action,
        status=disruption.status,
        version=disruption.version,
        title=disruption.title,
        description=disruption.description,
        delay_minutes=disruption.delay_minutes,
        effective_from=disruption.effective_from,
        effective_to=disruption.effective_to,
        closed_at=disruption.closed_at,
        source=disruption.source,
        entity_type=primary_type,
        entity_id=primary_id,
        line_id=line_strs[0] if len(line_strs) == 1 else (str(all_line_ids[0]) if all_line_ids else ""),
        line_ids=line_strs,
        stop_ids=stop_strs,
        trip_ids=trip_strs,
        related_entities=related,
    )
    disruption_envelope = build_core_event_envelope(
        disruption_payload,
        event_key=f"{disruption_payload.TYPE}:{disruption.id}:v{disruption.version}",
        occurred_at=occurred_at,
        correlation_id=effective_correlation_id,
    )
    enqueue(envelope=disruption_envelope, routing_key=disruption_payload.ROUTING_KEY)

    current_trip_mapping = _TRIP_EVENT_MAP.get(disruption.disruption_type)
    if action != "CLOSED" and current_trip_mapping is not None:
        trip_event_cls, op_status = current_trip_mapping
        for tid, trip_obj in sorted(current_trips.items(), key=lambda item: str(item[0])):
            _emit_trip_operational_event(
                event_cls=trip_event_cls,
                operational_status=op_status,
                delay_minutes=disruption.delay_minutes,
                trip_id=tid,
                trip=trip_obj,
                disruption=disruption,
                occurred_at=occurred_at,
                correlation_id=effective_correlation_id,
                fallback_line_ids=line_strs,
                fallback_stop_ids=stop_strs,
            )

    # Emit restoration/re-evaluated events for trips no longer affected after update or closure.
    effective_prev_type = previous_type or disruption.disruption_type
    if previous_trips and effective_prev_type in _TRIP_EVENT_MAP:
        cleared_ids = (
            set(previous_trips.keys())
            if action == "CLOSED" or current_trip_mapping is None
            else set(previous_trips.keys()) - set(current_trips.keys())
        )
        for tid in sorted(cleared_ids, key=str):
            trip_obj = previous_trips[tid]
            next_status, next_delay = _resolve_remaining_trip_state(tid, trip_obj, disruption=disruption)
            restored_cls = _STATUS_TO_EVENT_CLASS[next_status]
            _emit_trip_operational_event(
                event_cls=restored_cls,
                operational_status=next_status,
                delay_minutes=next_delay,
                trip_id=tid,
                trip=trip_obj,
                disruption=disruption,
                occurred_at=occurred_at,
                correlation_id=effective_correlation_id,
                fallback_line_ids=line_strs,
                fallback_stop_ids=stop_strs,
            )
