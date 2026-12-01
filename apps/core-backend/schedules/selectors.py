"""Read queries and A-01 date-resolution selectors for schedules and variants (FR-072, A-01)."""

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Prefetch, Q, QuerySet

from common.clock import Clock, default_clock
from network.models import Line
from schedules.models import Holiday, Schedule, ScheduleVariant


def operating_today(clock: Clock = default_clock) -> date:
    """Return the current local service date in OPERATING_TIMEZONE (A-01, NFR-033)."""
    return clock.now().astimezone(ZoneInfo(settings.OPERATING_TIMEZONE)).date()


def all_holidays(*, status: str | None = None) -> QuerySet[Holiday]:
    qs = Holiday.objects.all()
    if status:
        qs = qs.filter(status=status)
    return qs


def find_holiday(holiday_id: uuid.UUID) -> Holiday | None:
    return Holiday.objects.filter(id=holiday_id).first()


def _schedule_queryset() -> QuerySet[Schedule]:
    return Schedule.objects.select_related("line").prefetch_related(
        Prefetch(
            "variants",
            queryset=ScheduleVariant.objects.order_by("condition_type", "code", "id"),
        )
    )


def all_schedules(*, line_id: uuid.UUID | None = None, status: str | None = None) -> QuerySet[Schedule]:
    qs = _schedule_queryset()
    if line_id is not None:
        qs = qs.filter(line_id=line_id)
    if status:
        qs = qs.filter(status=status)
    return qs


def find_schedule(schedule_id: uuid.UUID) -> Schedule | None:
    return _schedule_queryset().filter(id=schedule_id).first()


def find_schedule_variant(schedule: Schedule, variant_id: uuid.UUID) -> ScheduleVariant | None:
    return ScheduleVariant.objects.filter(schedule=schedule, id=variant_id).first()


def schedule_covers_date(schedule: Schedule, service_date: date) -> bool:
    if schedule.valid_from is not None and service_date < schedule.valid_from:
        return False
    if schedule.valid_to is not None and service_date > schedule.valid_to:
        return False
    return True


def _match_special_date(variants: list[ScheduleVariant], service_date: date) -> ScheduleVariant | None:
    for variant in variants:
        if variant.condition_type != ScheduleVariant.ConditionType.SPECIAL_DATE:
            continue
        if variant.start_date is not None and variant.end_date is not None:
            if variant.start_date <= service_date <= variant.end_date:
                return variant
    return None


def _match_holiday(
    variants: list[ScheduleVariant],
    service_date: date,
    *,
    is_calendar_holiday: bool,
) -> ScheduleVariant | None:
    iso_date = service_date.isoformat()
    holiday_variants = [v for v in variants if v.condition_type == ScheduleVariant.ConditionType.HOLIDAY]
    for variant in holiday_variants:
        if iso_date in variant.holiday_dates:
            return variant
    if not is_calendar_holiday:
        return None
    for variant in holiday_variants:
        if not variant.holiday_dates:
            return variant
    return None


def _match_weekly(variants: list[ScheduleVariant], service_date: date) -> ScheduleVariant | None:
    iso_weekday = service_date.isoweekday()
    for variant in variants:
        if variant.condition_type == ScheduleVariant.ConditionType.WEEKLY and iso_weekday in variant.weekdays:
            return variant
    return None


def resolve_schedule_and_variant(
    line: Line,
    *,
    service_date: date,
) -> tuple[Schedule | None, ScheduleVariant | None]:
    """Resolve published schedule and single winning variant for a line and service date (FR-072, A-01).

    Precedence strictly follows A-01: SPECIAL_DATE > HOLIDAY > WEEKLY, with no fallback invention.
    """
    if line.status != Line.Status.ACTIVE:
        return (None, None)

    schedule = (
        Schedule.objects.filter(line=line, status=Schedule.Status.PUBLISHED)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=service_date))
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=service_date))
        .prefetch_related(
            Prefetch(
                "variants",
                queryset=ScheduleVariant.objects.filter(status=ScheduleVariant.Status.ACTIVE).order_by("code", "id"),
            )
        )
        .order_by("-revision", "-created_at")
        .first()
    )
    if schedule is None:
        return (None, None)

    active_variants = list(schedule.variants.all())
    special_match = _match_special_date(active_variants, service_date)
    if special_match is not None:
        return (schedule, special_match)

    is_calendar_holiday = Holiday.objects.filter(
        service_date=service_date,
        status=Holiday.Status.ACTIVE,
    ).exists()
    holiday_match = _match_holiday(active_variants, service_date, is_calendar_holiday=is_calendar_holiday)
    if holiday_match is not None:
        return (schedule, holiday_match)

    weekly_match = _match_weekly(active_variants, service_date)
    return (schedule, weekly_match)


def resolve_service_date(value: date | None, *, clock: Clock = default_clock) -> date:
    if value is not None:
        return value
    return operating_today(clock)


def to_service_date(instant: datetime) -> date:
    """Convert a UTC/aware datetime to its local calendar date in OPERATING_TIMEZONE (NFR-033)."""
    return instant.astimezone(ZoneInfo(settings.OPERATING_TIMEZONE)).date()
