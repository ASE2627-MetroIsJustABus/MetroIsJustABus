"""Staff network maintenance services (FR-069, FR-070, FR-071, FR-101, FR-103)."""

import uuid

from django.db import IntegrityError, transaction
from django.db.models import Max

from common.clock import Clock, default_clock
from common.errors import DomainError
from network.events import emit_line_changed, emit_stop_changed
from network.exceptions import (
    DuplicateLineError,
    DuplicateStopError,
    InvalidLineDataError,
    InvalidPatternDataError,
    InvalidStopDataError,
    InvalidStopReferenceError,
)
from network.models import Line, PatternStop, RoutePattern, Stop


def _normalize_required_text(value: str, error_cls: type[DomainError] = InvalidStopDataError) -> str:
    stripped = value.strip()
    if not stripped:
        raise error_cls()
    return stripped


def create_stop(*, code: str, name: str) -> Stop:
    """Create and persist a new active stop (FR-070)."""
    normalized_code = _normalize_required_text(code, InvalidStopDataError)
    normalized_name = _normalize_required_text(name, InvalidStopDataError)

    try:
        with transaction.atomic():
            return Stop.objects.create(
                code=normalized_code,
                name=normalized_name,
                status=Stop.Status.ACTIVE,
            )
    except IntegrityError as exc:
        raise DuplicateStopError() from exc


def update_stop(
    stop: Stop,
    *,
    code: str | None = None,
    name: str | None = None,
    clock: Clock = default_clock,
) -> Stop:
    """Update stop details, bump version, and emit an event if active (FR-069, FR-070)."""
    changed_fields: list[str] = []

    if code is not None:
        normalized_code = _normalize_required_text(code, InvalidStopDataError)
        if normalized_code != stop.code:
            stop.code = normalized_code
            changed_fields.append("code")

    if name is not None:
        normalized_name = _normalize_required_text(name, InvalidStopDataError)
        if normalized_name != stop.name:
            stop.name = normalized_name
            changed_fields.append("name")

    if not changed_fields:
        return stop

    stop.version += 1
    changed_fields.extend(["version", "updated_at"])

    try:
        with transaction.atomic():
            stop.save(update_fields=changed_fields)
            if stop.status == Stop.Status.ACTIVE:
                emit_stop_changed(stop, action="UPDATED", occurred_at=clock.now())
    except IntegrityError as exc:
        raise DuplicateStopError() from exc

    return stop


def deactivate_stop(stop: Stop, *, clock: Clock = default_clock) -> Stop:
    """Soft-deactivate a stop while preserving historical references (FR-069, FR-070, FR-103)."""
    if stop.status == Stop.Status.INACTIVE:
        return stop

    stop.status = Stop.Status.INACTIVE
    stop.version += 1
    with transaction.atomic():
        stop.save(update_fields=["status", "version", "updated_at"])
        emit_stop_changed(stop, action="DEACTIVATED", occurred_at=clock.now())
    return stop


def create_line(*, code: str, name: str) -> Line:
    """Create and persist a new active line (FR-071)."""
    normalized_code = _normalize_required_text(code, InvalidLineDataError)
    normalized_name = _normalize_required_text(name, InvalidLineDataError)

    try:
        with transaction.atomic():
            return Line.objects.create(
                code=normalized_code,
                name=normalized_name,
                status=Line.Status.ACTIVE,
            )
    except IntegrityError as exc:
        raise DuplicateLineError() from exc


def update_line(
    line: Line,
    *,
    code: str | None = None,
    name: str | None = None,
    clock: Clock = default_clock,
) -> Line:
    """Update line details, bump version, and emit an event if active (FR-069, FR-071)."""
    changed_fields: list[str] = []

    if code is not None:
        normalized_code = _normalize_required_text(code, InvalidLineDataError)
        if normalized_code != line.code:
            line.code = normalized_code
            changed_fields.append("code")

    if name is not None:
        normalized_name = _normalize_required_text(name, InvalidLineDataError)
        if normalized_name != line.name:
            line.name = normalized_name
            changed_fields.append("name")

    if not changed_fields:
        return line

    line.version += 1
    changed_fields.extend(["version", "updated_at"])

    try:
        with transaction.atomic():
            line.save(update_fields=changed_fields)
            if line.status == Line.Status.ACTIVE:
                emit_line_changed(line, action="UPDATED", occurred_at=clock.now())
    except IntegrityError as exc:
        raise DuplicateLineError() from exc

    return line


def deactivate_line(line: Line, *, clock: Clock = default_clock) -> Line:
    """Soft-deactivate a line while preserving historical patterns (FR-069, FR-071, FR-103)."""
    if line.status == Line.Status.INACTIVE:
        return line

    line.status = Line.Status.INACTIVE
    line.version += 1
    with transaction.atomic():
        line.save(update_fields=["status", "version", "updated_at"])
        emit_line_changed(line, action="DEACTIVATED", occurred_at=clock.now())
    return line


def set_line_pattern_stops(
    line: Line,
    *,
    direction_label: str,
    stop_ids: list[uuid.UUID],
    clock: Clock = default_clock,
) -> RoutePattern:
    """Publish a new ordered stop sequence revision for a line direction (FR-069, FR-071)."""
    normalized_direction = _normalize_required_text(direction_label, InvalidPatternDataError)
    if not stop_ids:
        raise InvalidPatternDataError()

    unique_ids = set(stop_ids)
    active_stops = Stop.objects.filter(id__in=unique_ids, status=Stop.Status.ACTIVE)
    active_stops_by_id = {stop.id: stop for stop in active_stops}
    if len(active_stops_by_id) != len(unique_ids):
        raise InvalidStopReferenceError()

    with transaction.atomic():
        previous_published = RoutePattern.objects.filter(
            line=line,
            direction_label=normalized_direction,
            status=RoutePattern.Status.PUBLISHED,
        )
        previous_stop_ids = list(
            PatternStop.objects.filter(pattern__in=previous_published).values_list("stop_id", flat=True)
        )
        previous_published.update(status=RoutePattern.Status.RETIRED)

        patterns_qs = RoutePattern.objects.filter(line=line, direction_label=normalized_direction)
        latest_revision = patterns_qs.aggregate(max_rev=Max("revision"))["max_rev"] or 0
        pattern = RoutePattern.objects.create(
            line=line,
            direction_label=normalized_direction,
            revision=latest_revision + 1,
            status=RoutePattern.Status.PUBLISHED,
        )
        pattern_stops = [
            PatternStop(pattern=pattern, stop=active_stops_by_id[stop_id], position=position)
            for position, stop_id in enumerate(stop_ids, start=1)
        ]
        PatternStop.objects.bulk_create(pattern_stops)

        if line.status == Line.Status.ACTIVE:
            emit_line_changed(
                line,
                action="PATTERN_UPDATED",
                occurred_at=clock.now(),
                extra_stop_ids=previous_stop_ids,
                pattern_revision=pattern.revision,
                direction_label=pattern.direction_label,
            )

    return pattern
