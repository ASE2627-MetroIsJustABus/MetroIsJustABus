"""Staff network maintenance services (FR-070, FR-071, FR-101, FR-103)."""

import uuid

from django.db import IntegrityError, transaction
from django.db.models import Max

from common.errors import DomainError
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


def update_stop(stop: Stop, *, code: str | None = None, name: str | None = None) -> Stop:
    """Update stop details and bump version when any field changes (FR-070)."""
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
    except IntegrityError as exc:
        raise DuplicateStopError() from exc

    return stop


def deactivate_stop(stop: Stop) -> Stop:
    """Soft-deactivate a stop while preserving historical references (FR-070, FR-103)."""
    if stop.status == Stop.Status.INACTIVE:
        return stop

    stop.status = Stop.Status.INACTIVE
    stop.version += 1
    stop.save(update_fields=["status", "version", "updated_at"])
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


def update_line(line: Line, *, code: str | None = None, name: str | None = None) -> Line:
    """Update line details and bump version when any field changes (FR-071)."""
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
    except IntegrityError as exc:
        raise DuplicateLineError() from exc

    return line


def deactivate_line(line: Line) -> Line:
    """Soft-deactivate a line while preserving historical patterns (FR-071, FR-103)."""
    if line.status == Line.Status.INACTIVE:
        return line

    line.status = Line.Status.INACTIVE
    line.version += 1
    line.save(update_fields=["status", "version", "updated_at"])
    return line


def set_line_pattern_stops(
    line: Line,
    *,
    direction_label: str,
    stop_ids: list[uuid.UUID],
) -> RoutePattern:
    """Publish a new ordered stop sequence revision for a line direction (FR-071)."""
    normalized_direction = _normalize_required_text(direction_label, InvalidPatternDataError)
    if not stop_ids:
        raise InvalidPatternDataError()

    unique_ids = set(stop_ids)
    active_stops_by_id = {
        stop.id: stop for stop in Stop.objects.filter(id__in=unique_ids, status=Stop.Status.ACTIVE)
    }
    if len(active_stops_by_id) != len(unique_ids):
        raise InvalidStopReferenceError()

    with transaction.atomic():
        RoutePattern.objects.filter(
            line=line,
            direction_label=normalized_direction,
            status=RoutePattern.Status.PUBLISHED,
        ).update(status=RoutePattern.Status.RETIRED)

        latest_revision = (
            RoutePattern.objects.filter(line=line, direction_label=normalized_direction).aggregate(
                max_rev=Max("revision")
            )["max_rev"]
            or 0
        )
        pattern = RoutePattern.objects.create(
            line=line,
            direction_label=normalized_direction,
            revision=latest_revision + 1,
            status=RoutePattern.Status.PUBLISHED,
        )
        PatternStop.objects.bulk_create(
            [
                PatternStop(
                    pattern=pattern,
                    stop=active_stops_by_id[stop_id],
                    position=position,
                )
                for position, stop_id in enumerate(stop_ids, start=1)
            ]
        )

    return pattern
