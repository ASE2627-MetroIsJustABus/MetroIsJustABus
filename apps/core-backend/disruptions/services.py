from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

import structlog
from django.db import transaction
from django.utils import timezone

from common.clock import Clock, default_clock, to_iso
from disruptions.exceptions import (
    InvalidDisruptionDataError,
    InvalidDisruptionPeriodError,
    InvalidDisruptionScopeError,
)
from disruptions.models import Disruption, DisruptionChange, DisruptionScope
from disruptions.selectors import find_disruption
from network.models import Line, Stop

logger = structlog.get_logger(__name__)

_MAX_TITLE_LENGTH = 160


def _ensure_aware(value: datetime, *, field_name: str) -> datetime:
    if timezone.is_naive(value):
        raise InvalidDisruptionPeriodError(f"{field_name} must include a timezone offset.")
    return value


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
        "source": disruption.source,
        "version": disruption.version,
        "scope": {
            "lineIds": [str(item) for item in line_ids],
            "stopIds": [str(item) for item in stop_ids],
            "tripIds": [str(item) for item in trip_ids],
        },
    }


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
    normalized_title = title.strip()
    if not normalized_title:
        raise InvalidDisruptionDataError("Title is required.")
    if len(normalized_title) > _MAX_TITLE_LENGTH:
        raise InvalidDisruptionDataError(f"Title must be at most {_MAX_TITLE_LENGTH} characters.")
    if disruption_type not in Disruption.DisruptionType.values:
        raise InvalidDisruptionDataError("Unsupported disruption type.")
    if source not in Disruption.Source.values:
        raise InvalidDisruptionDataError("Unsupported disruption source.")
    if delay_minutes is not None:
        if delay_minutes < 1:
            raise InvalidDisruptionDataError("Delay duration must be at least 1 minute.")
        if disruption_type != Disruption.DisruptionType.DELAY:
            raise InvalidDisruptionDataError("delayMinutes is only valid for DELAY disruptions.")

    now = clock.now()
    start_at = _ensure_aware(effective_from, field_name="effectiveFrom") if effective_from is not None else now
    end_at = _ensure_aware(effective_to, field_name="effectiveTo") if effective_to is not None else None
    if end_at is not None and end_at <= start_at:
        raise InvalidDisruptionPeriodError("effectiveTo must be after effectiveFrom.")

    unique_line_ids = list(dict.fromkeys(line_ids))
    unique_stop_ids = list(dict.fromkeys(stop_ids))
    unique_trip_ids = list(dict.fromkeys(trip_ids))
    if not (unique_line_ids or unique_stop_ids or unique_trip_ids or end_at is not None):
        raise InvalidDisruptionScopeError("At least one affected line, stop, trip, or end time must be provided.")

    initial_status = Disruption.Status.PLANNED if start_at > now else Disruption.Status.ACTIVE

    with transaction.atomic():
        active_lines = Line.objects.filter(id__in=unique_line_ids, status=Line.Status.ACTIVE)
        lines_by_id = {line.id: line for line in active_lines}
        if len(lines_by_id) != len(unique_line_ids):
            raise InvalidDisruptionScopeError("One or more referenced lines do not exist or are inactive.")

        active_stops = Stop.objects.filter(id__in=unique_stop_ids, status=Stop.Status.ACTIVE)
        stops_by_id = {stop.id: stop for stop in active_stops}
        if len(stops_by_id) != len(unique_stop_ids):
            raise InvalidDisruptionScopeError("One or more referenced stops do not exist or are inactive.")

        disruption = Disruption.objects.create(
            disruption_type=disruption_type,
            title=normalized_title,
            description=description.strip(),
            delay_minutes=delay_minutes,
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

        DisruptionChange.objects.create(
            disruption=disruption,
            action=DisruptionChange.Action.REGISTERED,
            actor_id=author_id,
            source=source,
            correlation_id=correlation_id,
            occurred_at=now,
            snapshot=_build_snapshot(
                disruption,
                line_ids=unique_line_ids,
                stop_ids=unique_stop_ids,
                trip_ids=unique_trip_ids,
            ),
        )

    logger.info(
        "disruption_registered",
        disruption_id=str(disruption.id),
        disruption_type=disruption.disruption_type,
        status=disruption.status,
        source=disruption.source,
    )
    return find_disruption(disruption.id)
