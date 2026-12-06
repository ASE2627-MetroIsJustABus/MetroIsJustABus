"""Staff schedule, variant, and calendar holiday services (FR-072, FR-074, A-01)."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time

import structlog
from django.db import IntegrityError, transaction
from django.db.models import Max
from metro_common.correlation import get_correlation_id

from common.clock import Clock, default_clock
from common.errors import DomainError
from network.models import Line, PatternStop, RoutePattern, Stop
from schedules.events import emit_schedule_changed
from schedules.exceptions import (
    DuplicateHolidayError,
    DuplicateTripIdentifierError,
    DuplicateVariantCodeError,
    InactiveNetworkReferenceError,
    InactiveScheduleLineError,
    InvalidHolidayDataError,
    InvalidScheduleDataError,
    InvalidStopTimeOrderError,
    InvalidTripDataError,
    InvalidVariantConditionError,
    ScheduleNotEditableError,
    SchedulePublishError,
    ScheduleVariantOverlapError,
    ScheduleWindowOverlapError,
)
from schedules.models import Holiday, Schedule, ScheduledTrip, ScheduleVariant, StopTime

logger = structlog.get_logger(__name__)

_UNSET = object()


@dataclass(frozen=True, slots=True)
class VariantSpec:
    code: str
    name: str
    condition_type: str
    weekdays: Sequence[int] | None = None
    holiday_dates: Sequence[date] | None = None
    start_date: date | None = None
    end_date: date | None = None


@dataclass(frozen=True, slots=True)
class StopTimeSpec:
    pattern_stop_id: uuid.UUID
    arrival_offset_minutes: int
    departure_offset_minutes: int


def _normalize_required_text(value: str, error_cls: type[DomainError]) -> str:
    """Strip whitespace from a required string or raise the given domain error."""
    stripped = value.strip()
    if not stripped:
        raise error_cls()
    return stripped


def _validate_validity_window(valid_from: date | None, valid_to: date | None) -> None:
    """Ensure a schedule's validity end date is not earlier than its start date."""
    if valid_from is not None and valid_to is not None and valid_to < valid_from:
        raise InvalidScheduleDataError("validTo must be on or after validFrom.")


def windows_overlap(
    start_a: date | None,
    end_a: date | None,
    start_b: date | None,
    end_b: date | None,
) -> bool:
    """Return whether two closed/open-ended date windows share at least one calendar day."""
    if end_a is not None and start_b is not None and end_a < start_b:
        return False
    if end_b is not None and start_a is not None and end_b < start_a:
        return False
    return True


def _normalize_weekly_condition(
    weekdays: Sequence[int] | None,
    holiday_dates: Sequence[date] | None,
    start_date: date | None,
    end_date: date | None,
) -> tuple[list[int], list[str], date | None, date | None]:
    """Validate and deduplicate ISO weekday numbers (1-7) for a WEEKLY variant."""
    if holiday_dates or start_date is not None or end_date is not None:
        raise InvalidVariantConditionError("WEEKLY variants accept only weekdays.")
    if not weekdays:
        raise InvalidVariantConditionError("WEEKLY variants require at least one weekday (1-7).")
    normalized_days: list[int] = []
    for day in weekdays:
        if isinstance(day, bool) or not isinstance(day, int) or day < 1 or day > 7:
            raise InvalidVariantConditionError("Weekdays must be ISO integers between 1 (Mon) and 7 (Sun).")
        if day not in normalized_days:
            normalized_days.append(day)
    normalized_days.sort()
    return (normalized_days, [], None, None)


def _normalize_holiday_condition(
    weekdays: Sequence[int] | None,
    holiday_dates: Sequence[date] | None,
    start_date: date | None,
    end_date: date | None,
) -> tuple[list[int], list[str], date | None, date | None]:
    """Validate and sort optional explicit ISO holiday dates for a HOLIDAY variant."""
    if weekdays or start_date is not None or end_date is not None:
        raise InvalidVariantConditionError("HOLIDAY variants accept only optional holidayDates.")
    iso_dates = sorted({day.isoformat() for day in (holiday_dates or ())})
    return ([], iso_dates, None, None)


def _normalize_special_date_condition(
    weekdays: Sequence[int] | None,
    holiday_dates: Sequence[date] | None,
    start_date: date | None,
    end_date: date | None,
) -> tuple[list[int], list[str], date | None, date | None]:
    """Validate and normalize inclusive date bounds for a SPECIAL_DATE variant."""
    if weekdays or holiday_dates:
        raise InvalidVariantConditionError("SPECIAL_DATE variants accept only startDate and endDate.")
    if start_date is None:
        raise InvalidVariantConditionError("SPECIAL_DATE variants require startDate.")
    effective_end = end_date if end_date is not None else start_date
    if effective_end < start_date:
        raise InvalidVariantConditionError("SPECIAL_DATE endDate must be on or after startDate.")
    return ([], [], start_date, effective_end)


def _validate_and_normalize_condition(
    *,
    condition_type: str,
    weekdays: Sequence[int] | None,
    holiday_dates: Sequence[date] | None,
    start_date: date | None,
    end_date: date | None,
) -> tuple[list[int], list[str], date | None, date | None]:
    """Dispatch condition validation and normalization to the matching variant tier handler."""
    if condition_type == ScheduleVariant.ConditionType.WEEKLY:
        return _normalize_weekly_condition(weekdays, holiday_dates, start_date, end_date)
    if condition_type == ScheduleVariant.ConditionType.HOLIDAY:
        return _normalize_holiday_condition(weekdays, holiday_dates, start_date, end_date)
    if condition_type == ScheduleVariant.ConditionType.SPECIAL_DATE:
        return _normalize_special_date_condition(weekdays, holiday_dates, start_date, end_date)
    raise InvalidVariantConditionError("Unsupported variant condition type.")


def variants_overlap(first: ScheduleVariant, second: ScheduleVariant) -> bool:
    """Return True if two variants at the same A-01 priority tier can match the same date (FR-074)."""
    if first.condition_type != second.condition_type:
        return False

    if first.condition_type == ScheduleVariant.ConditionType.WEEKLY:
        return bool(set(first.weekdays) & set(second.weekdays))

    if first.condition_type == ScheduleVariant.ConditionType.SPECIAL_DATE:
        if first.start_date is None or first.end_date is None or second.start_date is None or second.end_date is None:
            return False
        return first.start_date <= second.end_date and second.start_date <= first.end_date

    # HOLIDAY: empty holiday_dates means catch-all for every active calendar holiday.
    if not first.holiday_dates or not second.holiday_dates:
        return True
    return bool(set(first.holiday_dates) & set(second.holiday_dates))


def _assert_no_same_tier_overlap(
    schedule: Schedule,
    candidate: ScheduleVariant,
    *,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Reject an active variant if it overlaps another active variant at the same tier (FR-074)."""
    if candidate.status != ScheduleVariant.Status.ACTIVE:
        return
    peers = ScheduleVariant.objects.filter(
        schedule=schedule,
        status=ScheduleVariant.Status.ACTIVE,
        condition_type=candidate.condition_type,
    )
    if exclude_id is not None:
        peers = peers.exclude(id=exclude_id)
    for peer in peers:
        if variants_overlap(candidate, peer):
            raise ScheduleVariantOverlapError()


def _emit_holiday_schedule_changes(holiday: Holiday, *, action: str, occurred_at: datetime) -> None:
    """Emit ScheduleChanged events for published schedules that have an active HOLIDAY variant (FR-069)."""
    affected_schedules = (
        Schedule.objects.filter(
            status=Schedule.Status.PUBLISHED,
            variants__status=ScheduleVariant.Status.ACTIVE,
            variants__condition_type=ScheduleVariant.ConditionType.HOLIDAY,
        )
        .distinct()
        .order_by("id")
    )
    suffix = f"holiday:{holiday.id}:{holiday.updated_at.isoformat()}:{action}"
    for schedule in affected_schedules:
        emit_schedule_changed(
            schedule,
            action=action,
            occurred_at=occurred_at,
            event_key_suffix=suffix,
        )


def create_holiday(*, service_date: date, name: str, clock: Clock = default_clock) -> Holiday:
    """Register an explicit calendar holiday date for HOLIDAY variants (FR-069, FR-072, A-01)."""
    normalized_name = _normalize_required_text(name, InvalidHolidayDataError)
    try:
        with transaction.atomic():
            holiday = Holiday.objects.create(
                service_date=service_date,
                name=normalized_name,
                status=Holiday.Status.ACTIVE,
            )
            _emit_holiday_schedule_changes(holiday, action="HOLIDAY_UPDATED", occurred_at=clock.now())
            return holiday
    except IntegrityError as exc:
        raise DuplicateHolidayError() from exc


def update_holiday(
    holiday: Holiday,
    *,
    service_date: date | None = None,
    name: str | None = None,
    clock: Clock = default_clock,
) -> Holiday:
    """Update holiday date or name cleanly while preserving uniqueness (FR-069, FR-072)."""
    changed_fields: list[str] = []

    if service_date is not None and service_date != holiday.service_date:
        holiday.service_date = service_date
        changed_fields.append("service_date")

    if name is not None:
        normalized_name = _normalize_required_text(name, InvalidHolidayDataError)
        if normalized_name != holiday.name:
            holiday.name = normalized_name
            changed_fields.append("name")

    if not changed_fields:
        return holiday

    changed_fields.append("updated_at")
    try:
        with transaction.atomic():
            holiday.save(update_fields=changed_fields)
            if holiday.status == Holiday.Status.ACTIVE:
                _emit_holiday_schedule_changes(holiday, action="HOLIDAY_UPDATED", occurred_at=clock.now())
    except IntegrityError as exc:
        raise DuplicateHolidayError() from exc

    return holiday


def deactivate_holiday(holiday: Holiday, *, clock: Clock = default_clock) -> Holiday:
    """Soft-deactivate a holiday entry while preserving audit history (FR-069, FR-103)."""
    if holiday.status == Holiday.Status.INACTIVE:
        return holiday
    holiday.status = Holiday.Status.INACTIVE
    with transaction.atomic():
        holiday.save(update_fields=["status", "updated_at"])
        _emit_holiday_schedule_changes(holiday, action="HOLIDAY_UPDATED", occurred_at=clock.now())
    return holiday


def _create_variant_locked(schedule: Schedule, spec: VariantSpec) -> ScheduleVariant:
    """Validate, check same-tier overlaps, and persist a new active schedule variant."""
    code = _normalize_required_text(spec.code, InvalidVariantConditionError)
    name = _normalize_required_text(spec.name, InvalidVariantConditionError)
    weekdays, holiday_dates, start_date, end_date = _validate_and_normalize_condition(
        condition_type=spec.condition_type,
        weekdays=spec.weekdays,
        holiday_dates=spec.holiday_dates,
        start_date=spec.start_date,
        end_date=spec.end_date,
    )
    candidate = ScheduleVariant(
        schedule=schedule,
        code=code,
        name=name,
        condition_type=spec.condition_type,
        status=ScheduleVariant.Status.ACTIVE,
        weekdays=weekdays,
        holiday_dates=holiday_dates,
        start_date=start_date,
        end_date=end_date,
    )
    _assert_no_same_tier_overlap(schedule, candidate)
    try:
        candidate.save()
    except IntegrityError as exc:
        raise DuplicateVariantCodeError() from exc
    return candidate


def create_schedule(
    *,
    line: Line,
    name: str,
    valid_from: date | None = None,
    valid_to: date | None = None,
    variants: Sequence[VariantSpec] = (),
) -> Schedule:
    """Create a new draft schedule revision (and optional initial variants) for an active line (FR-072)."""
    normalized_name = _normalize_required_text(name, InvalidScheduleDataError)
    _validate_validity_window(valid_from, valid_to)

    with transaction.atomic():
        locked_line = Line.objects.select_for_update().get(id=line.id)
        if locked_line.status != Line.Status.ACTIVE:
            raise InactiveScheduleLineError()

        latest_revision = Schedule.objects.filter(line=locked_line).aggregate(max_rev=Max("revision"))["max_rev"] or 0
        schedule = Schedule.objects.create(
            line=locked_line,
            name=normalized_name,
            revision=latest_revision + 1,
            status=Schedule.Status.DRAFT,
            valid_from=valid_from,
            valid_to=valid_to,
        )
        for spec in variants:
            _create_variant_locked(schedule, spec)

    logger.info(
        "schedule_created",
        schedule_id=str(schedule.id),
        line_id=str(locked_line.id),
        revision=schedule.revision,
        correlation_id=get_correlation_id(),
    )
    return schedule


def update_schedule(
    schedule: Schedule,
    *,
    name: object = _UNSET,
    valid_from: object = _UNSET,
    valid_to: object = _UNSET,
) -> Schedule:
    """Edit metadata or validity dates on a draft schedule (FR-072)."""
    with transaction.atomic():
        locked = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()

        changed_fields: list[str] = []
        if name is not _UNSET:
            if not isinstance(name, str):
                raise InvalidScheduleDataError()
            normalized_name = _normalize_required_text(name, InvalidScheduleDataError)
            if normalized_name != locked.name:
                locked.name = normalized_name
                changed_fields.append("name")

        if valid_from is not _UNSET:
            new_from = valid_from if isinstance(valid_from, date) or valid_from is None else _UNSET
            if new_from is _UNSET:
                raise InvalidScheduleDataError()
            if new_from != locked.valid_from:
                locked.valid_from = new_from
                changed_fields.append("valid_from")

        if valid_to is not _UNSET:
            new_to = valid_to if isinstance(valid_to, date) or valid_to is None else _UNSET
            if new_to is _UNSET:
                raise InvalidScheduleDataError()
            if new_to != locked.valid_to:
                locked.valid_to = new_to
                changed_fields.append("valid_to")

        _validate_validity_window(locked.valid_from, locked.valid_to)

        if not changed_fields:
            return locked

        locked.version += 1
        changed_fields.extend(["version", "updated_at"])
        locked.save(update_fields=changed_fields)

    logger.info(
        "schedule_updated",
        schedule_id=str(locked.id),
        version=locked.version,
        correlation_id=get_correlation_id(),
    )
    return locked


def add_schedule_variant(schedule: Schedule, spec: VariantSpec) -> ScheduleVariant:
    """Add an active operating-condition variant to a draft schedule (FR-072, FR-074)."""
    with transaction.atomic():
        locked = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()
        variant = _create_variant_locked(locked, spec)
        locked.version += 1
        locked.save(update_fields=["version", "updated_at"])
    return variant


def _coerce_weekdays(value: object) -> list[int] | None:
    """Coerce a raw weekdays input into a list of integers or raise InvalidVariantConditionError."""
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise InvalidVariantConditionError("Weekdays must be a list of integers between 1 and 7.")
    days: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            raise InvalidVariantConditionError("Weekdays must be ISO integers between 1 (Mon) and 7 (Sun).")
        days.append(item)
    return days


def _coerce_holiday_dates(value: object) -> list[date] | None:
    """Coerce a raw holidayDates input into date objects or raise InvalidVariantConditionError."""
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise InvalidVariantConditionError("holidayDates must be a list of ISO dates.")
    parsed: list[date] = []
    for item in value:
        if isinstance(item, date):
            parsed.append(item)
        elif isinstance(item, str):
            parsed.append(date.fromisoformat(item))
        else:
            raise InvalidVariantConditionError("holidayDates must contain valid ISO dates.")
    return parsed


def _coerce_optional_date(value: object, field_name: str) -> date | None:
    """Validate that an optional date field is None or a date instance."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    raise InvalidVariantConditionError(f"{field_name} must be a valid date.")


def _apply_variant_text_fields(
    variant: ScheduleVariant,
    *,
    code: object,
    name: object,
) -> bool:
    """Apply normalized code and name updates to a variant and return whether anything changed."""
    changed = False
    if code is not _UNSET:
        if not isinstance(code, str):
            raise InvalidVariantConditionError()
        normalized_code = _normalize_required_text(code, InvalidVariantConditionError)
        if normalized_code != variant.code:
            variant.code = normalized_code
            changed = True

    if name is not _UNSET:
        if not isinstance(name, str):
            raise InvalidVariantConditionError()
        normalized_name = _normalize_required_text(name, InvalidVariantConditionError)
        if normalized_name != variant.name:
            variant.name = normalized_name
            changed = True

    return changed


def _apply_variant_condition_fields(
    variant: ScheduleVariant,
    *,
    condition_type: object,
    weekdays: object,
    holiday_dates: object,
    start_date: object,
    end_date: object,
) -> bool:
    """Normalize and apply operating-condition updates to a variant, returning whether anything changed."""
    if condition_type is _UNSET:
        target_condition = variant.condition_type
    elif isinstance(condition_type, str):
        target_condition = condition_type
    else:
        raise InvalidVariantConditionError("Unsupported variant condition type.")

    condition_changed = target_condition != variant.condition_type
    next_weekdays = (
        (None if condition_changed else list(variant.weekdays)) if weekdays is _UNSET else _coerce_weekdays(weekdays)
    )
    next_holidays = (
        (None if condition_changed else [date.fromisoformat(item) for item in variant.holiday_dates])
        if holiday_dates is _UNSET
        else _coerce_holiday_dates(holiday_dates)
    )
    next_start = (
        (None if condition_changed else variant.start_date)
        if start_date is _UNSET
        else _coerce_optional_date(start_date, "startDate")
    )
    next_end = (
        (None if condition_changed else variant.end_date)
        if end_date is _UNSET
        else _coerce_optional_date(end_date, "endDate")
    )

    norm_days, norm_holidays, norm_start, norm_end = _validate_and_normalize_condition(
        condition_type=target_condition,
        weekdays=next_weekdays,
        holiday_dates=next_holidays,
        start_date=next_start,
        end_date=next_end,
    )

    if (
        variant.condition_type == target_condition
        and variant.weekdays == norm_days
        and variant.holiday_dates == norm_holidays
        and variant.start_date == norm_start
        and variant.end_date == norm_end
    ):
        return False

    variant.condition_type = target_condition
    variant.weekdays = norm_days
    variant.holiday_dates = norm_holidays
    variant.start_date = norm_start
    variant.end_date = norm_end
    return True


def update_schedule_variant(
    schedule: Schedule,
    variant: ScheduleVariant,
    *,
    code: object = _UNSET,
    name: object = _UNSET,
    condition_type: object = _UNSET,
    weekdays: object = _UNSET,
    holiday_dates: object = _UNSET,
    start_date: object = _UNSET,
    end_date: object = _UNSET,
    status: object = _UNSET,
) -> ScheduleVariant:
    """Update a variant inside a draft schedule and re-check FR-074 overlap rules."""
    with transaction.atomic():
        locked_schedule = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked_schedule.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()

        locked_variant = ScheduleVariant.objects.select_for_update().get(id=variant.id, schedule=locked_schedule)
        changed = _apply_variant_text_fields(locked_variant, code=code, name=name)
        changed |= _apply_variant_condition_fields(
            locked_variant,
            condition_type=condition_type,
            weekdays=weekdays,
            holiday_dates=holiday_dates,
            start_date=start_date,
            end_date=end_date,
        )

        if status is not _UNSET:
            if status not in ScheduleVariant.Status.values:
                raise InvalidVariantConditionError("Unsupported variant status.")
            if status != locked_variant.status:
                locked_variant.status = str(status)
                changed = True

        if not changed:
            return locked_variant

        _assert_no_same_tier_overlap(locked_schedule, locked_variant, exclude_id=locked_variant.id)
        locked_variant.version += 1
        try:
            locked_variant.save()
        except IntegrityError as exc:
            raise DuplicateVariantCodeError() from exc

        locked_schedule.version += 1
        locked_schedule.save(update_fields=["version", "updated_at"])
        return locked_variant


def deactivate_schedule_variant(schedule: Schedule, variant: ScheduleVariant) -> ScheduleVariant:
    """Soft-deactivate a variant inside a draft schedule (FR-072, FR-103)."""
    with transaction.atomic():
        locked_schedule = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked_schedule.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()
        locked_variant = ScheduleVariant.objects.select_for_update().get(id=variant.id, schedule=locked_schedule)
        if locked_variant.status == ScheduleVariant.Status.INACTIVE:
            return locked_variant
        locked_variant.status = ScheduleVariant.Status.INACTIVE
        locked_variant.version += 1
        locked_variant.save(update_fields=["status", "version", "updated_at"])

        locked_schedule.version += 1
        locked_schedule.save(update_fields=["version", "updated_at"])
        return locked_variant


def _assert_publishable_variants(schedule: Schedule) -> list[ScheduleVariant]:
    """Lock and verify that a schedule has at least one active, non-overlapping variant (FR-074)."""
    active_variants = list(
        ScheduleVariant.objects.select_for_update()
        .filter(schedule=schedule, status=ScheduleVariant.Status.ACTIVE)
        .order_by("condition_type", "code", "id")
    )
    if not active_variants:
        raise SchedulePublishError("A schedule must have at least one active variant before publishing.")

    for idx, first in enumerate(active_variants):
        for second in active_variants[idx + 1 :]:
            if variants_overlap(first, second):
                raise ScheduleVariantOverlapError()

    return active_variants


def _assert_active_trips_consistent(schedule: Schedule, active_variants: Sequence[ScheduleVariant]) -> None:
    """Validate that every active trip in the schedule references active stops with ordered stop times."""
    active_trips = list(
        ScheduledTrip.objects.select_for_update()
        .filter(variant__in=active_variants, status=ScheduledTrip.Status.ACTIVE)
        .select_related("pattern")
        .prefetch_related("stop_times")
        .order_by("start_time", "public_identifier", "id")
    )
    for trip in active_trips:
        specs = [
            StopTimeSpec(
                pattern_stop_id=item.pattern_stop_id,
                arrival_offset_minutes=item.arrival_offset_minutes,
                departure_offset_minutes=item.departure_offset_minutes,
            )
            for item in trip.stop_times.all()
        ]
        _validate_pattern_and_stop_times(schedule, trip.pattern, specs)


def _resolve_overlapping_published_schedules(
    line: Line,
    schedule: Schedule,
    *,
    supersede_existing: bool,
    now: datetime,
) -> int:
    """Reject or retire existing published schedules whose validity windows overlap the candidate."""
    overlapping_published = [
        existing
        for existing in Schedule.objects.select_for_update()
        .filter(line=line, status=Schedule.Status.PUBLISHED)
        .exclude(id=schedule.id)
        if windows_overlap(
            schedule.valid_from,
            schedule.valid_to,
            existing.valid_from,
            existing.valid_to,
        )
    ]
    if not overlapping_published:
        return 0
    if not supersede_existing:
        raise ScheduleWindowOverlapError()

    for existing in overlapping_published:
        existing.status = Schedule.Status.RETIRED
        existing.retired_at = now
        existing.version += 1
        existing.save(update_fields=["status", "retired_at", "version", "updated_at"])
        emit_schedule_changed(existing, action="SUPERSEDED", occurred_at=now)
    return len(overlapping_published)


def publish_schedule(
    schedule: Schedule,
    *,
    supersede_existing: bool = False,
    clock: Clock = default_clock,
) -> Schedule:
    """Validate FR-074/A-01 invariants and publish a draft schedule revision (FR-072)."""
    now = clock.now()
    with transaction.atomic():
        locked_line = Line.objects.select_for_update().get(id=schedule.line_id)
        if locked_line.status != Line.Status.ACTIVE:
            raise InactiveScheduleLineError()

        locked_schedule = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked_schedule.status != Schedule.Status.DRAFT:
            raise SchedulePublishError("Only draft schedules can be published.")

        active_variants = _assert_publishable_variants(locked_schedule)
        _assert_active_trips_consistent(locked_schedule, active_variants)
        superseded_count = _resolve_overlapping_published_schedules(
            locked_line,
            locked_schedule,
            supersede_existing=supersede_existing,
            now=now,
        )

        locked_schedule.status = Schedule.Status.PUBLISHED
        locked_schedule.published_at = now
        locked_schedule.version += 1
        locked_schedule.save(update_fields=["status", "published_at", "version", "updated_at"])
        emit_schedule_changed(locked_schedule, action="PUBLISHED", occurred_at=now)

    logger.info(
        "schedule_published",
        schedule_id=str(locked_schedule.id),
        line_id=str(locked_line.id),
        revision=locked_schedule.revision,
        superseded_count=superseded_count,
        correlation_id=get_correlation_id(),
    )
    return locked_schedule


def retire_schedule(schedule: Schedule, *, clock: Clock = default_clock) -> Schedule:
    """Retire a draft or published schedule while preserving historical snapshots (FR-075, FR-103)."""
    now = clock.now()
    with transaction.atomic():
        locked = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked.status == Schedule.Status.RETIRED:
            return locked
        was_published = locked.status == Schedule.Status.PUBLISHED
        locked.status = Schedule.Status.RETIRED
        locked.retired_at = now
        locked.version += 1
        locked.save(update_fields=["status", "retired_at", "version", "updated_at"])
        if was_published:
            emit_schedule_changed(locked, action="RETIRED", occurred_at=now)
    return locked


def revise_schedule(source_schedule: Schedule) -> Schedule:
    """Clone an existing schedule revision and its active variants into a new editable DRAFT revision (FR-072)."""
    with transaction.atomic():
        locked_line = Line.objects.select_for_update().get(id=source_schedule.line_id)
        if locked_line.status != Line.Status.ACTIVE:
            raise InactiveScheduleLineError()

        locked_source = Schedule.objects.select_for_update().get(id=source_schedule.id)
        latest_revision = Schedule.objects.filter(line=locked_line).aggregate(max_rev=Max("revision"))["max_rev"] or 0
        draft = Schedule.objects.create(
            line=locked_line,
            name=locked_source.name,
            revision=latest_revision + 1,
            status=Schedule.Status.DRAFT,
            valid_from=locked_source.valid_from,
            valid_to=locked_source.valid_to,
        )
        source_variants = list(
            ScheduleVariant.objects.filter(
                schedule=locked_source,
                status=ScheduleVariant.Status.ACTIVE,
            ).order_by("condition_type", "code", "id")
        )
        cloned_variants = [
            ScheduleVariant(
                id=uuid.uuid4(),
                schedule=draft,
                code=variant.code,
                name=variant.name,
                condition_type=variant.condition_type,
                status=ScheduleVariant.Status.ACTIVE,
                weekdays=list(variant.weekdays),
                holiday_dates=list(variant.holiday_dates),
                start_date=variant.start_date,
                end_date=variant.end_date,
            )
            for variant in source_variants
        ]
        ScheduleVariant.objects.bulk_create(cloned_variants)
        variant_map = {source.id: cloned for source, cloned in zip(source_variants, cloned_variants, strict=True)}

        source_trips = list(
            ScheduledTrip.objects.filter(
                variant__in=source_variants,
                status=ScheduledTrip.Status.ACTIVE,
            )
            .prefetch_related("stop_times")
            .order_by("start_time", "public_identifier", "id")
        )
        cloned_trips: list[ScheduledTrip] = []
        cloned_stop_times: list[StopTime] = []
        for trip in source_trips:
            new_trip = ScheduledTrip(
                id=uuid.uuid4(),
                variant=variant_map[trip.variant_id],
                pattern_id=trip.pattern_id,
                public_identifier=trip.public_identifier,
                start_time=trip.start_time,
                status=ScheduledTrip.Status.ACTIVE,
            )
            cloned_trips.append(new_trip)
            for st in trip.stop_times.all():
                cloned_stop_times.append(
                    StopTime(
                        scheduled_trip=new_trip,
                        pattern_stop_id=st.pattern_stop_id,
                        arrival_offset_minutes=st.arrival_offset_minutes,
                        departure_offset_minutes=st.departure_offset_minutes,
                    )
                )
        if cloned_trips:
            ScheduledTrip.objects.bulk_create(cloned_trips)
        if cloned_stop_times:
            StopTime.objects.bulk_create(cloned_stop_times)

    logger.info(
        "schedule_revised",
        source_schedule_id=str(locked_source.id),
        draft_schedule_id=str(draft.id),
        revision=draft.revision,
        correlation_id=get_correlation_id(),
    )
    return draft


def _assert_pattern_stops_active(pattern_stops: Sequence[PatternStop]) -> None:
    """Verify every stop in the route pattern is currently active (FR-074)."""
    for pattern_stop in pattern_stops:
        if pattern_stop.stop.status != Stop.Status.ACTIVE:
            raise InactiveNetworkReferenceError("Route pattern references an inactive stop.")


def _validate_trip_pattern(schedule: Schedule, pattern: RoutePattern) -> list[PatternStop]:
    """Validate that a trip's route pattern belongs to the schedule line, is published, and uses active stops."""
    if pattern.line_id != schedule.line_id:
        raise InvalidTripDataError("Route pattern must belong to the same line as the schedule.")
    if pattern.status != RoutePattern.Status.PUBLISHED:
        raise InactiveNetworkReferenceError("Trips must reference a published route pattern.")

    pattern_stops = list(PatternStop.objects.select_related("stop").filter(pattern=pattern).order_by("position", "id"))
    if not pattern_stops:
        raise InvalidTripDataError("Route pattern must contain at least one stop.")

    _assert_pattern_stops_active(pattern_stops)
    return pattern_stops


def _index_stop_time_specs(
    stop_times: Sequence[StopTimeSpec],
    expected_count: int,
) -> dict[uuid.UUID, StopTimeSpec]:
    """Validate individual stop-time offsets, uniqueness, and count, returning a map by pattern_stop_id."""
    if len(stop_times) != expected_count:
        raise InvalidStopTimeOrderError("Stop times must be specified once for each stop in the route pattern.")

    specs_by_ps_id: dict[uuid.UUID, StopTimeSpec] = {}
    for spec in stop_times:
        if (
            isinstance(spec.arrival_offset_minutes, bool)
            or isinstance(spec.departure_offset_minutes, bool)
            or spec.arrival_offset_minutes < 0
            or spec.departure_offset_minutes < spec.arrival_offset_minutes
        ):
            raise InvalidStopTimeOrderError("Each stop departure offset must be >= its non-negative arrival offset.")
        if spec.pattern_stop_id in specs_by_ps_id:
            raise InvalidStopTimeOrderError("Duplicate patternStopId entries are not allowed for the same trip.")
        specs_by_ps_id[spec.pattern_stop_id] = spec
    return specs_by_ps_id


def _order_stop_times_by_pattern(
    pattern_stops: Sequence[PatternStop],
    specs_by_ps_id: dict[uuid.UUID, StopTimeSpec],
) -> list[tuple[PatternStop, int, int]]:
    """Align stop times to pattern stop order and enforce monotonic non-decreasing arrival/departure offsets."""
    ordered: list[tuple[PatternStop, int, int]] = []
    previous_departure = -1
    for pattern_stop in pattern_stops:
        matched = specs_by_ps_id.get(pattern_stop.id)
        if matched is None:
            raise InvalidStopTimeOrderError("Stop times do not match the selected route pattern stops.")
        if matched.arrival_offset_minutes < previous_departure:
            raise InvalidStopTimeOrderError("Stop arrival cannot precede the previous stop departure.")
        previous_departure = matched.departure_offset_minutes
        ordered.append((pattern_stop, matched.arrival_offset_minutes, matched.departure_offset_minutes))
    return ordered


def _validate_pattern_and_stop_times(
    schedule: Schedule,
    pattern: RoutePattern,
    stop_times: Sequence[StopTimeSpec],
) -> list[tuple[PatternStop, int, int]]:
    """Validate pattern line/status, active stops, full coverage, and monotonic offsets (FR-073, FR-074)."""
    pattern_stops = _validate_trip_pattern(schedule, pattern)
    specs_by_ps_id = _index_stop_time_specs(stop_times, len(pattern_stops))
    return _order_stop_times_by_pattern(pattern_stops, specs_by_ps_id)


def _replace_trip_stop_times(
    trip: ScheduledTrip,
    ordered_rows: Sequence[tuple[PatternStop, int, int]],
    *,
    clear_existing: bool = False,
) -> None:
    """Persist ordered StopTime rows for a scheduled trip, optionally replacing prior rows."""
    if clear_existing:
        StopTime.objects.filter(scheduled_trip=trip).delete()
    StopTime.objects.bulk_create(
        [
            StopTime(
                scheduled_trip=trip,
                pattern_stop=pattern_stop,
                arrival_offset_minutes=arr_offset,
                departure_offset_minutes=dep_offset,
            )
            for pattern_stop, arr_offset, dep_offset in ordered_rows
        ]
    )


def _bump_schedule_and_variant(schedule: Schedule, variant: ScheduleVariant) -> None:
    """Increment version counters on a schedule variant and its parent schedule after a mutation."""
    variant.version += 1
    variant.save(update_fields=["version", "updated_at"])
    schedule.version += 1
    schedule.save(update_fields=["version", "updated_at"])


def create_scheduled_trip(
    schedule: Schedule,
    variant: ScheduleVariant,
    *,
    pattern: RoutePattern,
    public_identifier: str,
    start_time: time,
    stop_times: Sequence[StopTimeSpec],
) -> ScheduledTrip:
    """Create a scheduled trip with validated ordered stop times inside a draft schedule (FR-073, FR-074)."""
    normalized_id = _normalize_required_text(public_identifier, InvalidTripDataError)
    with transaction.atomic():
        locked_schedule = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked_schedule.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()

        locked_variant = ScheduleVariant.objects.select_for_update().get(id=variant.id, schedule=locked_schedule)
        if locked_variant.status != ScheduleVariant.Status.ACTIVE:
            raise InvalidTripDataError("Cannot add trips to an inactive schedule variant.")

        locked_pattern = RoutePattern.objects.select_for_update().get(id=pattern.id)
        ordered_rows = _validate_pattern_and_stop_times(locked_schedule, locked_pattern, stop_times)

        try:
            trip = ScheduledTrip.objects.create(
                variant=locked_variant,
                pattern=locked_pattern,
                public_identifier=normalized_id,
                start_time=start_time,
                status=ScheduledTrip.Status.ACTIVE,
            )
        except IntegrityError as exc:
            raise DuplicateTripIdentifierError() from exc

        _replace_trip_stop_times(trip, ordered_rows)
        _bump_schedule_and_variant(locked_schedule, locked_variant)

    logger.info(
        "scheduled_trip_created",
        trip_id=str(trip.id),
        variant_id=str(locked_variant.id),
        schedule_id=str(locked_schedule.id),
        correlation_id=get_correlation_id(),
    )
    return trip


def _apply_trip_scalar_updates(
    trip: ScheduledTrip,
    *,
    public_identifier: str | None,
    start_time: time | None,
    status: str | None,
) -> bool:
    """Apply validated identifier, start_time, and status updates to a trip, returning whether it changed."""
    changed = False
    if public_identifier is not None:
        normalized_id = _normalize_required_text(public_identifier, InvalidTripDataError)
        if normalized_id != trip.public_identifier:
            trip.public_identifier = normalized_id
            changed = True

    if start_time is not None and start_time != trip.start_time:
        trip.start_time = start_time
        changed = True

    if status is not None:
        if status not in ScheduledTrip.Status.values:
            raise InvalidTripDataError("Unsupported scheduled trip status.")
        if status != trip.status:
            trip.status = status
            changed = True

    return changed


def _resolve_target_trip_pattern(
    trip: ScheduledTrip,
    *,
    pattern: RoutePattern | None,
    stop_times: Sequence[StopTimeSpec] | None,
) -> tuple[RoutePattern, bool]:
    """Lock and return the target route pattern for a trip update and whether the pattern changed."""
    if pattern is not None and pattern.id != trip.pattern_id:
        if stop_times is None:
            raise InvalidTripDataError("Changing pattern requires providing updated stopTimes.")
        target_pattern = RoutePattern.objects.select_for_update().get(id=pattern.id)
        trip.pattern = target_pattern
        return (target_pattern, True)
    return (RoutePattern.objects.select_for_update().get(id=trip.pattern_id), False)


def update_scheduled_trip(
    schedule: Schedule,
    variant: ScheduleVariant,
    trip: ScheduledTrip,
    *,
    pattern: RoutePattern | None = None,
    public_identifier: str | None = None,
    start_time: time | None = None,
    stop_times: Sequence[StopTimeSpec] | None = None,
    status: str | None = None,
) -> ScheduledTrip:
    """Update trip metadata, route pattern, or stop times on a draft schedule (FR-073, FR-074)."""
    with transaction.atomic():
        locked_schedule = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked_schedule.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()

        locked_variant = ScheduleVariant.objects.select_for_update().get(id=variant.id, schedule=locked_schedule)
        if locked_variant.status != ScheduleVariant.Status.ACTIVE:
            raise InvalidTripDataError("Cannot edit trips of an inactive schedule variant.")

        locked_trip = ScheduledTrip.objects.select_for_update().get(id=trip.id, variant=locked_variant)
        changed = _apply_trip_scalar_updates(
            locked_trip,
            public_identifier=public_identifier,
            start_time=start_time,
            status=status,
        )
        target_pattern, pattern_changed = _resolve_target_trip_pattern(
            locked_trip,
            pattern=pattern,
            stop_times=stop_times,
        )
        changed |= pattern_changed

        ordered_rows: list[tuple[PatternStop, int, int]] | None = None
        if stop_times is not None:
            ordered_rows = _validate_pattern_and_stop_times(locked_schedule, target_pattern, stop_times)
            changed = True
        elif locked_trip.status == ScheduledTrip.Status.ACTIVE and changed:
            existing_specs = [
                StopTimeSpec(
                    pattern_stop_id=item.pattern_stop_id,
                    arrival_offset_minutes=item.arrival_offset_minutes,
                    departure_offset_minutes=item.departure_offset_minutes,
                )
                for item in StopTime.objects.filter(scheduled_trip=locked_trip).select_related("pattern_stop")
            ]
            _validate_pattern_and_stop_times(locked_schedule, target_pattern, existing_specs)

        if not changed:
            return locked_trip

        locked_trip.version += 1
        try:
            locked_trip.save()
        except IntegrityError as exc:
            raise DuplicateTripIdentifierError() from exc

        if ordered_rows is not None:
            _replace_trip_stop_times(locked_trip, ordered_rows, clear_existing=True)

        _bump_schedule_and_variant(locked_schedule, locked_variant)

    logger.info(
        "scheduled_trip_updated",
        trip_id=str(locked_trip.id),
        version=locked_trip.version,
        correlation_id=get_correlation_id(),
    )
    return locked_trip


def deactivate_scheduled_trip(schedule: Schedule, variant: ScheduleVariant, trip: ScheduledTrip) -> ScheduledTrip:
    """Soft-deactivate a scheduled trip inside a draft schedule variant (FR-073, FR-103)."""
    with transaction.atomic():
        locked_schedule = Schedule.objects.select_for_update().get(id=schedule.id)
        if locked_schedule.status != Schedule.Status.DRAFT:
            raise ScheduleNotEditableError()
        locked_variant = ScheduleVariant.objects.select_for_update().get(id=variant.id, schedule=locked_schedule)
        locked_trip = ScheduledTrip.objects.select_for_update().get(id=trip.id, variant=locked_variant)
        if locked_trip.status == ScheduledTrip.Status.INACTIVE:
            return locked_trip
        locked_trip.status = ScheduledTrip.Status.INACTIVE
        locked_trip.version += 1
        locked_trip.save(update_fields=["status", "version", "updated_at"])
        _bump_schedule_and_variant(locked_schedule, locked_variant)
    return locked_trip
