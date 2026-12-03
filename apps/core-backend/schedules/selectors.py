"""Read queries and A-01 date-resolution selectors for schedules, variants, and trips (FR-072, FR-073, A-01)."""

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any  # Any: nested schedule and departure JSON response structures
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Prefetch, Q, QuerySet

from common.clock import Clock, default_clock
from network.models import Line, RoutePattern, Stop
from schedules.models import Holiday, Schedule, ScheduledTrip, ScheduleVariant, StopTime


def _stop_time_prefetch() -> Prefetch:
    return Prefetch(
        "stop_times",
        queryset=StopTime.objects.select_related("scheduled_trip", "pattern_stop__stop").order_by(
            "pattern_stop__position",
            "id",
        ),
    )


def _trip_queryset(*, active_only: bool = False) -> QuerySet[ScheduledTrip]:
    qs = ScheduledTrip.objects.select_related("pattern").prefetch_related(_stop_time_prefetch())
    if active_only:
        qs = qs.filter(status=ScheduledTrip.Status.ACTIVE)
    return qs.order_by("start_time", "public_identifier", "id")


def _variant_queryset(*, active_only: bool = False) -> QuerySet[ScheduleVariant]:
    qs = ScheduleVariant.objects.prefetch_related(Prefetch("trips", queryset=_trip_queryset(active_only=active_only)))
    if active_only:
        return qs.filter(status=ScheduleVariant.Status.ACTIVE).order_by("code", "id")
    return qs.order_by("condition_type", "code", "id")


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
        Prefetch("variants", queryset=_variant_queryset(active_only=False))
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
    return _variant_queryset(active_only=False).filter(schedule=schedule, id=variant_id).first()


def variant_trips(variant: ScheduleVariant, *, status: str | None = None) -> QuerySet[ScheduledTrip]:
    qs = _trip_queryset(active_only=False).filter(variant=variant)
    if status:
        qs = qs.filter(status=status)
    return qs


def find_scheduled_trip(variant: ScheduleVariant, trip_id: uuid.UUID) -> ScheduledTrip | None:
    return _trip_queryset(active_only=False).filter(variant=variant, id=trip_id).first()


def find_pattern(pattern_id: uuid.UUID) -> RoutePattern | None:
    return RoutePattern.objects.filter(id=pattern_id).first()


def schedule_covers_date(schedule: Schedule, service_date: date) -> bool:
    """Return True when service_date falls within the schedule's inclusive validity window."""
    if schedule.valid_from is not None and service_date < schedule.valid_from:
        return False
    if schedule.valid_to is not None and service_date > schedule.valid_to:
        return False
    return True


def _match_special_date(variants: list[ScheduleVariant], service_date: date) -> ScheduleVariant | None:
    """Return the active SPECIAL_DATE variant whose inclusive date range covers service_date."""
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
    """Return the active HOLIDAY variant matching an explicit date or an active calendar holiday."""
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
    """Return the active WEEKLY variant matching service_date's ISO weekday (1=Mon .. 7=Sun)."""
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
    """Resolve published schedule and single winning variant for a line and service date (FR-006, FR-072, A-01).

    Precedence strictly follows A-01: SPECIAL_DATE > HOLIDAY > WEEKLY, with no fallback invention.
    """
    if line.status != Line.Status.ACTIVE:
        return (None, None)

    schedule = (
        Schedule.objects.filter(line=line, status=Schedule.Status.PUBLISHED)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=service_date))
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=service_date))
        .prefetch_related(Prefetch("variants", queryset=_variant_queryset(active_only=True)))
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
    """Return value when provided, otherwise the current local service date in OPERATING_TIMEZONE."""
    if value is not None:
        return value
    return operating_today(clock)


def to_service_date(instant: datetime) -> date:
    """Convert a UTC/aware datetime to its local calendar date in OPERATING_TIMEZONE (NFR-033)."""
    return instant.astimezone(ZoneInfo(settings.OPERATING_TIMEZONE)).date()


def materialize_service_instant(service_date: date, start_time: time, offset_minutes: int) -> tuple[datetime, str, int]:
    """Materialize a dated UTC instant and local wall-clock time respecting OPERATING_TIMEZONE and DST (A-01)."""
    tz = ZoneInfo(settings.OPERATING_TIMEZONE)
    start_local = datetime.combine(service_date, start_time, tzinfo=tz)
    instant_utc = start_local.astimezone(timezone.utc) + timedelta(minutes=offset_minutes)
    local_dt = instant_utc.astimezone(tz)
    day_offset = (local_dt.date() - service_date).days
    return (instant_utc, local_dt.time().strftime("%H:%M:%S"), day_offset)


def _serialize_stop_time_for_date(
    trip: ScheduledTrip,
    stop_time: StopTime,
    *,
    service_date: date,
) -> dict[str, Any]:
    """Serialize one stop time of a trip materialized for service_date (FR-004, FR-073)."""
    arr_utc, arr_local, arr_day = materialize_service_instant(
        service_date,
        trip.start_time,
        stop_time.arrival_offset_minutes,
    )
    dep_utc, dep_local, dep_day = materialize_service_instant(
        service_date,
        trip.start_time,
        stop_time.departure_offset_minutes,
    )
    return {
        "id": str(stop_time.id),
        "patternStopId": str(stop_time.pattern_stop_id),
        "position": stop_time.pattern_stop.position,
        "stopId": str(stop_time.pattern_stop.stop_id),
        "stopCode": stop_time.pattern_stop.stop.code,
        "stopName": stop_time.pattern_stop.stop.name,
        "arrivalOffsetMinutes": stop_time.arrival_offset_minutes,
        "departureOffsetMinutes": stop_time.departure_offset_minutes,
        "arrivalTime": arr_local,
        "arrivalDayOffset": arr_day,
        "departureTime": dep_local,
        "departureDayOffset": dep_day,
        "scheduledArrivalAt": arr_utc,
        "scheduledDepartureAt": dep_utc,
    }


def _serialize_trip_for_date(trip: ScheduledTrip, *, service_date: date) -> dict[str, Any]:
    """Serialize one scheduled trip with its ordered materialized stop times for service_date (FR-004)."""
    return {
        "id": str(trip.id),
        "publicIdentifier": trip.public_identifier,
        "patternId": str(trip.pattern_id),
        "directionLabel": trip.pattern.direction_label,
        "startTime": trip.start_time.strftime("%H:%M:%S"),
        "stopTimes": [
            _serialize_stop_time_for_date(trip, st, service_date=service_date)
            for st in trip.stop_times.all()
        ],
    }


def line_schedule_body(line: Line, *, service_date: date) -> dict[str, Any]:
    """Return resolved published schedule, A-01 variant, and dated trips/stop times for a line (FR-004, FR-073)."""
    schedule, variant = resolve_schedule_and_variant(line, service_date=service_date)
    trips_payload = (
        [_serialize_trip_for_date(trip, service_date=service_date) for trip in variant.trips.all()]
        if variant is not None
        else []
    )
    return {
        "lineId": str(line.id),
        "lineCode": line.code,
        "lineName": line.name,
        "serviceDate": service_date.isoformat(),
        "schedule": schedule,
        "variant": variant,
        "trips": trips_payload,
    }


def stop_departures_body(stop: Stop, *, service_date: date) -> dict[str, Any]:
    """Return ordered planned departures at a stop across active lines for service_date (FR-073, A-01)."""
    departures: list[dict[str, Any]] = []
    for line in Line.objects.filter(status=Line.Status.ACTIVE).order_by("code", "id"):
        schedule, variant = resolve_schedule_and_variant(line, service_date=service_date)
        if schedule is None or variant is None:
            continue
        for trip in variant.trips.all():
            for stop_time in trip.stop_times.all():
                if stop_time.pattern_stop.stop_id != stop.id:
                    continue
                arr_utc, arr_local, arr_day = materialize_service_instant(
                    service_date,
                    trip.start_time,
                    stop_time.arrival_offset_minutes,
                )
                dep_utc, dep_local, dep_day = materialize_service_instant(
                    service_date,
                    trip.start_time,
                    stop_time.departure_offset_minutes,
                )
                departures.append(
                    {
                        "lineId": str(line.id),
                        "lineCode": line.code,
                        "lineName": line.name,
                        "scheduleId": str(schedule.id),
                        "scheduleRevision": schedule.revision,
                        "variantId": str(variant.id),
                        "variantCode": variant.code,
                        "tripId": str(trip.id),
                        "publicIdentifier": trip.public_identifier,
                        "patternId": str(trip.pattern_id),
                        "directionLabel": trip.pattern.direction_label,
                        "patternStopId": str(stop_time.pattern_stop_id),
                        "stopPosition": stop_time.pattern_stop.position,
                        "arrivalTime": arr_local,
                        "arrivalDayOffset": arr_day,
                        "departureTime": dep_local,
                        "departureDayOffset": dep_day,
                        "scheduledArrivalAt": arr_utc,
                        "scheduledDepartureAt": dep_utc,
                    }
                )
    departures.sort(
        key=lambda item: (
            item["scheduledDepartureAt"],
            item["lineCode"],
            item["publicIdentifier"],
            item["stopPosition"],
        )
    )
    return {
        "stopId": str(stop.id),
        "stopCode": stop.code,
        "stopName": stop.name,
        "serviceDate": service_date.isoformat(),
        "departures": departures,
    }
