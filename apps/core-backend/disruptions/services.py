from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import structlog
from django.db import transaction

from common.clock import Clock, default_clock, to_iso
from disruptions.events import collect_impacted_trips, emit_disruption_events
from disruptions.exceptions import (
    DisruptionAlreadyClosedError,
    DisruptionNotFoundError,
    InvalidDisruptionDataError,
    InvalidDisruptionPeriodError,
    InvalidDisruptionScopeError,
)
from disruptions.models import Disruption, DisruptionChange, DisruptionScope
from disruptions.selectors import ensure_aware_datetime, find_disruption
from network.models import Line, Stop

logger = structlog.get_logger(__name__)

_MAX_TITLE_LENGTH = 160


class _UnsetType:
    """Sentinel distinguishing omitted optional update arguments from explicit None."""


UNSET = _UnsetType()


def _build_snapshot(
    disruption: Disruption,
    *,
    line_ids: Sequence[UUID],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
) -> dict[str, object]:
    return {
        "type": disruption.disruption_type,
        "status": disruption.status,
        "title": disruption.title,
        "description": disruption.description,
        "delayMinutes": disruption.delay_minutes,
        "effectiveFrom": to_iso(disruption.effective_from),
        "effectiveTo": to_iso(disruption.effective_to) if disruption.effective_to is not None else None,
        "closedAt": to_iso(disruption.closed_at) if disruption.closed_at is not None else None,
        "source": disruption.source,
        "version": disruption.version,
        "scope": {
            "lineIds": [str(item) for item in line_ids],
            "stopIds": [str(item) for item in stop_ids],
            "tripIds": [str(item) for item in trip_ids],
        },
    }


def _validate_title_and_delay(
    *,
    disruption_type: str,
    title: str,
    delay_minutes: int | None,
) -> tuple[str, int | None]:
    normalized_title = title.strip()
    if not normalized_title:
        raise InvalidDisruptionDataError("Title is required.")
    if len(normalized_title) > _MAX_TITLE_LENGTH:
        raise InvalidDisruptionDataError(f"Title must be at most {_MAX_TITLE_LENGTH} characters.")
    if disruption_type not in Disruption.DisruptionType.values:
        raise InvalidDisruptionDataError("Unsupported disruption type.")
    if delay_minutes is not None:
        if delay_minutes < 1:
            raise InvalidDisruptionDataError("Delay duration must be at least 1 minute.")
        if disruption_type != Disruption.DisruptionType.DELAY:
            raise InvalidDisruptionDataError("delayMinutes is only valid for DELAY disruptions.")
    return normalized_title, delay_minutes


def _resolve_active_scope(
    *,
    line_ids: Sequence[UUID],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
) -> tuple[list[UUID], dict[UUID, Line], list[UUID], dict[UUID, Stop], list[UUID]]:
    unique_line_ids = list(dict.fromkeys(line_ids))
    unique_stop_ids = list(dict.fromkeys(stop_ids))
    unique_trip_ids = list(dict.fromkeys(trip_ids))

    active_lines = Line.objects.filter(id__in=unique_line_ids, status=Line.Status.ACTIVE)
    lines_by_id = {line.id: line for line in active_lines}
    if len(lines_by_id) != len(unique_line_ids):
        raise InvalidDisruptionScopeError("One or more referenced lines do not exist or are inactive.")

    active_stops = Stop.objects.filter(id__in=unique_stop_ids, status=Stop.Status.ACTIVE)
    stops_by_id = {stop.id: stop for stop in active_stops}
    if len(stops_by_id) != len(unique_stop_ids):
        raise InvalidDisruptionScopeError("One or more referenced stops do not exist or are inactive.")

    return unique_line_ids, lines_by_id, unique_stop_ids, stops_by_id, unique_trip_ids


def _read_scope_ids(disruption: Disruption) -> tuple[list[UUID], list[UUID], list[UUID]]:
    line_ids: list[UUID] = []
    stop_ids: list[UUID] = []
    trip_ids: list[UUID] = []
    for scope_item in DisruptionScope.objects.filter(disruption=disruption).order_by("id"):
        if scope_item.target_type == DisruptionScope.TargetType.LINE and scope_item.line_id is not None:
            line_ids.append(scope_item.line_id)
        elif scope_item.target_type == DisruptionScope.TargetType.STOP and scope_item.stop_id is not None:
            stop_ids.append(scope_item.stop_id)
        elif scope_item.target_type == DisruptionScope.TargetType.TRIP and scope_item.trip_id is not None:
            trip_ids.append(scope_item.trip_id)
    return line_ids, stop_ids, trip_ids


def _lock_disruption(disruption_id: UUID) -> Disruption:
    try:
        return Disruption.objects.select_for_update().get(id=disruption_id)
    except Disruption.DoesNotExist as exc:
        raise DisruptionNotFoundError("Disruption not found.") from exc


def _record_change(
    disruption: Disruption,
    *,
    action: str,
    actor_id: UUID,
    source: str,
    correlation_id: str,
    occurred_at: datetime,
    line_ids: Sequence[UUID],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
) -> None:
    DisruptionChange.objects.create(
        disruption=disruption,
        action=action,
        actor_id=actor_id,
        source=source,
        correlation_id=correlation_id,
        occurred_at=occurred_at,
        snapshot=_build_snapshot(
            disruption,
            line_ids=line_ids,
            stop_ids=stop_ids,
            trip_ids=trip_ids,
        ),
    )


def _build_scope_rows(
    disruption: Disruption,
    *,
    lines_by_id: dict[UUID, Line],
    line_ids: Sequence[UUID],
    stops_by_id: dict[UUID, Stop],
    stop_ids: Sequence[UUID],
    trip_ids: Sequence[UUID],
) -> list[DisruptionScope]:
    target_type = DisruptionScope.TargetType
    rows: list[DisruptionScope] = []
    for line_id in line_ids:
        rows.append(DisruptionScope(disruption=disruption, target_type=target_type.LINE, line=lines_by_id[line_id]))
    for stop_id in stop_ids:
        rows.append(DisruptionScope(disruption=disruption, target_type=target_type.STOP, stop=stops_by_id[stop_id]))
    for trip_id in trip_ids:
        rows.append(DisruptionScope(disruption=disruption, target_type=target_type.TRIP, trip_id=trip_id))
    return rows


def _resolve_change_source(source: str | None, *, fallback: str) -> str:
    candidate = fallback if source is None else source
    if candidate not in Disruption.Source.values:
        raise InvalidDisruptionDataError("Unsupported disruption source.")
    return candidate


def register_disruption(
    *,
    author_id: UUID,
    disruption_type: str,
    title: str,
    description: str = "",
    delay_minutes: int | None = None,
    effective_from: datetime | None = None,
    effective_to: datetime | None = None,
    line_ids: Sequence[UUID] = (),
    stop_ids: Sequence[UUID] = (),
    trip_ids: Sequence[UUID] = (),
    source: str = Disruption.Source.STAFF,
    correlation_id: str = "",
    clock: Clock = default_clock,
) -> Disruption:
    """Register a new operational disruption with validated scope, period, and change record (FR-090, DES-01)."""
    normalized_title, validated_delay = _validate_title_and_delay(
        disruption_type=disruption_type,
        title=title,
        delay_minutes=delay_minutes,
    )
    source = _resolve_change_source(source, fallback=Disruption.Source.STAFF)

    now = clock.now()
    start_at = ensure_aware_datetime(effective_from, field_name="effectiveFrom") if effective_from is not None else now
    end_at = ensure_aware_datetime(effective_to, field_name="effectiveTo") if effective_to is not None else None
    if end_at is not None and end_at <= start_at:
        raise InvalidDisruptionPeriodError("effectiveTo must be after effectiveFrom.")

    initial_status = Disruption.Status.PLANNED if start_at > now else Disruption.Status.ACTIVE

    with transaction.atomic():
        unique_line_ids, lines_by_id, unique_stop_ids, stops_by_id, unique_trip_ids = _resolve_active_scope(
            line_ids=line_ids,
            stop_ids=stop_ids,
            trip_ids=trip_ids,
        )
        if not (unique_line_ids or unique_stop_ids or unique_trip_ids or end_at is not None):
            raise InvalidDisruptionScopeError("At least one affected line, stop, trip, or end time must be provided.")

        disruption = Disruption.objects.create(
            disruption_type=disruption_type,
            title=normalized_title,
            description=description.strip(),
            delay_minutes=validated_delay,
            status=initial_status,
            effective_from=start_at,
            effective_to=end_at,
            source=source,
            author_id=author_id,
        )

        scope_rows = _build_scope_rows(
            disruption,
            lines_by_id=lines_by_id,
            line_ids=unique_line_ids,
            stops_by_id=stops_by_id,
            stop_ids=unique_stop_ids,
            trip_ids=unique_trip_ids,
        )
        if scope_rows:
            DisruptionScope.objects.bulk_create(scope_rows)

        _record_change(
            disruption,
            action=DisruptionChange.Action.REGISTERED,
            actor_id=author_id,
            source=source,
            correlation_id=correlation_id,
            occurred_at=now,
            line_ids=unique_line_ids,
            stop_ids=unique_stop_ids,
            trip_ids=unique_trip_ids,
        )
        emit_disruption_events(
            disruption,
            action="CREATED",
            occurred_at=now,
            correlation_id=correlation_id,
            line_ids=unique_line_ids,
            stop_ids=unique_stop_ids,
            trip_ids=unique_trip_ids,
        )

    logger.info(
        "disruption_registered",
        disruption_id=str(disruption.id),
        disruption_type=disruption.disruption_type,
        status=disruption.status,
        source=disruption.source,
    )
    return find_disruption(disruption.id)


def update_disruption(
    *,
    disruption_id: UUID,
    actor_id: UUID,
    disruption_type: str | _UnsetType = UNSET,
    title: str | _UnsetType = UNSET,
    description: str | _UnsetType = UNSET,
    delay_minutes: int | None | _UnsetType = UNSET,
    effective_from: datetime | _UnsetType = UNSET,
    effective_to: datetime | None | _UnsetType = UNSET,
    line_ids: Sequence[UUID] | _UnsetType = UNSET,
    stop_ids: Sequence[UUID] | _UnsetType = UNSET,
    trip_ids: Sequence[UUID] | _UnsetType = UNSET,
    source: str | None = None,
    correlation_id: str = "",
    clock: Clock = default_clock,
) -> Disruption:
    """Update editable disruption details, period, or scope and append an UPDATED change record (FR-092, DES-01)."""
    now = clock.now()
    scope_provided = not all(isinstance(v, _UnsetType) for v in (line_ids, stop_ids, trip_ids))

    with transaction.atomic():
        disruption = _lock_disruption(disruption_id)
        if disruption.status == Disruption.Status.CLOSED:
            raise DisruptionAlreadyClosedError("Closed disruptions cannot be modified.")
        change_source = _resolve_change_source(source, fallback=disruption.source)

        next_type = disruption.disruption_type if isinstance(disruption_type, _UnsetType) else disruption_type
        raw_title = disruption.title if isinstance(title, _UnsetType) else title
        next_description = disruption.description if isinstance(description, _UnsetType) else description.strip()
        if isinstance(delay_minutes, _UnsetType):
            candidate_delay = None if next_type != Disruption.DisruptionType.DELAY else disruption.delay_minutes
        else:
            candidate_delay = delay_minutes

        normalized_title, validated_delay = _validate_title_and_delay(
            disruption_type=next_type,
            title=raw_title,
            delay_minutes=candidate_delay,
        )

        start_at = (
            disruption.effective_from
            if isinstance(effective_from, _UnsetType)
            else ensure_aware_datetime(effective_from, field_name="effectiveFrom")
        )
        if isinstance(effective_to, _UnsetType):
            end_at = disruption.effective_to
        elif effective_to is None:
            end_at = None
        else:
            end_at = ensure_aware_datetime(effective_to, field_name="effectiveTo")

        if end_at is not None and end_at <= start_at:
            raise InvalidDisruptionPeriodError("effectiveTo must be after effectiveFrom.")

        cur_line_ids, cur_stop_ids, cur_trip_ids = _read_scope_ids(disruption)
        previous_type = disruption.disruption_type
        previous_trips = collect_impacted_trips(
            disruption,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
        )
        if scope_provided:
            next_line_ids, lines_by_id, next_stop_ids, stops_by_id, next_trip_ids = _resolve_active_scope(
                line_ids=cur_line_ids if isinstance(line_ids, _UnsetType) else line_ids,
                stop_ids=cur_stop_ids if isinstance(stop_ids, _UnsetType) else stop_ids,
                trip_ids=cur_trip_ids if isinstance(trip_ids, _UnsetType) else trip_ids,
            )
        else:
            next_line_ids, next_stop_ids, next_trip_ids = cur_line_ids, cur_stop_ids, cur_trip_ids
            lines_by_id, stops_by_id = {}, {}

        if not (next_line_ids or next_stop_ids or next_trip_ids or end_at is not None):
            raise InvalidDisruptionScopeError("At least one affected line, stop, trip, or end time must be provided.")

        next_status = Disruption.Status.PLANNED if start_at > now else Disruption.Status.ACTIVE

        changed_fields: list[str] = []
        if next_type != disruption.disruption_type:
            disruption.disruption_type = next_type
            changed_fields.append("disruption_type")
        if normalized_title != disruption.title:
            disruption.title = normalized_title
            changed_fields.append("title")
        if next_description != disruption.description:
            disruption.description = next_description
            changed_fields.append("description")
        if validated_delay != disruption.delay_minutes:
            disruption.delay_minutes = validated_delay
            changed_fields.append("delay_minutes")
        if start_at != disruption.effective_from:
            disruption.effective_from = start_at
            changed_fields.append("effective_from")
        if end_at != disruption.effective_to:
            disruption.effective_to = end_at
            changed_fields.append("effective_to")
        if next_status != disruption.status:
            disruption.status = next_status
            changed_fields.append("status")

        next_scope = (next_line_ids, next_stop_ids, next_trip_ids)
        cur_scope = (cur_line_ids, cur_stop_ids, cur_trip_ids)
        scope_changed = scope_provided and next_scope != cur_scope
        if not changed_fields and not scope_changed:
            return find_disruption(disruption.id)

        if scope_changed:
            DisruptionScope.objects.filter(disruption=disruption).delete()
            scope_rows = _build_scope_rows(
                disruption,
                lines_by_id=lines_by_id,
                line_ids=next_line_ids,
                stops_by_id=stops_by_id,
                stop_ids=next_stop_ids,
                trip_ids=next_trip_ids,
            )
            if scope_rows:
                DisruptionScope.objects.bulk_create(scope_rows)

        disruption.version += 1
        changed_fields.extend(["version", "updated_at"])
        disruption.save(update_fields=changed_fields)

        _record_change(
            disruption,
            action=DisruptionChange.Action.UPDATED,
            actor_id=actor_id,
            source=change_source,
            correlation_id=correlation_id,
            occurred_at=now,
            line_ids=next_line_ids,
            stop_ids=next_stop_ids,
            trip_ids=next_trip_ids,
        )
        emit_disruption_events(
            disruption,
            action="UPDATED",
            occurred_at=now,
            correlation_id=correlation_id,
            line_ids=next_line_ids,
            stop_ids=next_stop_ids,
            trip_ids=next_trip_ids,
            previous_type=previous_type,
            previous_trips=previous_trips,
            previous_line_ids=cur_line_ids,
            previous_stop_ids=cur_stop_ids,
        )

    logger.info(
        "disruption_updated",
        disruption_id=str(disruption.id),
        status=disruption.status,
        version=disruption.version,
    )
    return find_disruption(disruption.id)


def extend_disruption(
    *,
    disruption_id: UUID,
    actor_id: UUID,
    effective_to: datetime,
    source: str | None = None,
    correlation_id: str = "",
    clock: Clock = default_clock,
) -> Disruption:
    """Extend a bounded disruption end time forward and record an UPDATED change (FR-092, DES-01)."""
    now = clock.now()
    new_end = ensure_aware_datetime(effective_to, field_name="effectiveTo")

    with transaction.atomic():
        disruption = _lock_disruption(disruption_id)
        if disruption.status == Disruption.Status.CLOSED:
            raise DisruptionAlreadyClosedError("Closed disruptions cannot be extended.")
        change_source = _resolve_change_source(source, fallback=disruption.source)
        if disruption.effective_to is None:
            raise InvalidDisruptionPeriodError("Open-ended disruptions have no end time to extend.")
        if new_end <= disruption.effective_from:
            raise InvalidDisruptionPeriodError("effectiveTo must be after effectiveFrom.")
        if new_end <= disruption.effective_to:
            raise InvalidDisruptionPeriodError("effectiveTo must be after the current effectiveTo.")

        cur_line_ids, cur_stop_ids, cur_trip_ids = _read_scope_ids(disruption)
        previous_trips = collect_impacted_trips(
            disruption,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
        )
        next_status = Disruption.Status.PLANNED if disruption.effective_from > now else Disruption.Status.ACTIVE
        update_fields = ["effective_to", "version", "updated_at"]
        if next_status != disruption.status:
            disruption.status = next_status
            update_fields.append("status")

        disruption.effective_to = new_end
        disruption.version += 1
        disruption.save(update_fields=update_fields)

        _record_change(
            disruption,
            action=DisruptionChange.Action.UPDATED,
            actor_id=actor_id,
            source=change_source,
            correlation_id=correlation_id,
            occurred_at=now,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
        )
        emit_disruption_events(
            disruption,
            action="UPDATED",
            occurred_at=now,
            correlation_id=correlation_id,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
            previous_type=disruption.disruption_type,
            previous_trips=previous_trips,
            previous_line_ids=cur_line_ids,
            previous_stop_ids=cur_stop_ids,
        )

    logger.info(
        "disruption_extended",
        disruption_id=str(disruption.id),
        effective_to=to_iso(new_end),
        version=disruption.version,
    )
    return find_disruption(disruption.id)


def close_disruption(
    *,
    disruption_id: UUID,
    actor_id: UUID,
    source: str | None = None,
    correlation_id: str = "",
    clock: Clock = default_clock,
) -> Disruption:
    """Close an operational disruption and append a CLOSED audit record (FR-092, DES-01)."""
    now = clock.now()

    with transaction.atomic():
        disruption = _lock_disruption(disruption_id)
        if disruption.status == Disruption.Status.CLOSED:
            return find_disruption(disruption.id)
        change_source = _resolve_change_source(source, fallback=disruption.source)

        cur_line_ids, cur_stop_ids, cur_trip_ids = _read_scope_ids(disruption)
        previous_trips = collect_impacted_trips(
            disruption,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
        )
        disruption.status = Disruption.Status.CLOSED
        disruption.closed_at = now
        disruption.version += 1
        disruption.save(update_fields=["status", "closed_at", "version", "updated_at"])

        _record_change(
            disruption,
            action=DisruptionChange.Action.CLOSED,
            actor_id=actor_id,
            source=change_source,
            correlation_id=correlation_id,
            occurred_at=now,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
        )
        emit_disruption_events(
            disruption,
            action="CLOSED",
            occurred_at=now,
            correlation_id=correlation_id,
            line_ids=cur_line_ids,
            stop_ids=cur_stop_ids,
            trip_ids=cur_trip_ids,
            previous_type=disruption.disruption_type,
            previous_trips=previous_trips,
            previous_line_ids=cur_line_ids,
            previous_stop_ids=cur_stop_ids,
        )

    logger.info(
        "disruption_closed",
        disruption_id=str(disruption.id),
        status=disruption.status,
        version=disruption.version,
    )
    return find_disruption(disruption.id)
