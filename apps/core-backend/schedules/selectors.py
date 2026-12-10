"""Read queries and A-01 date-resolution selectors for schedules, variants, and trips (FR-072, FR-073, A-01)."""

import uuid
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Any  # Any: nested schedule and departure JSON response structures
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import Prefetch, Q, QuerySet

from common.clock import Clock, default_clock
from disruptions.models import Disruption
from disruptions.selectors import (
    disruption_impacts_by_target,
    list_disruptions,
    resolve_trip_disruptions,
    resolve_trip_operational_state,
)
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


def _expected_stop_instants(
    *,
    service_date: date,
    start_time: time,
    arrival_offset_minutes: int,
    departure_offset_minutes: int,
    operational_status: str,
    delay_minutes: int | None,
    planned_arrival: tuple[datetime, str, int],
    planned_departure: tuple[datetime, str, int],
) -> tuple[datetime | None, str | None, int | None, datetime | None, str | None, int | None, datetime]:
    """Compute expected arrival/departure fields and chronological sort instant for a stop time (FR-005, FR-013)."""
    if operational_status == "CANCELLED":
        return (None, None, None, None, None, None, planned_departure[0])
    if operational_status == "DELAYED" and delay_minutes:
        exp_arr = materialize_service_instant(service_date, start_time, arrival_offset_minutes + delay_minutes)
        exp_dep = materialize_service_instant(service_date, start_time, departure_offset_minutes + delay_minutes)
        return (*exp_arr, *exp_dep, exp_dep[0])
    return (*planned_arrival, *planned_departure, planned_departure[0])


def _stop_time_timing_fields(
    trip: ScheduledTrip,
    stop_time: StopTime,
    *,
    service_date: date,
    operational_status: str,
    delay_minutes: int | None,
) -> tuple[dict[str, Any], datetime]:
    """Compute planned and disruption-adjusted timing fields plus sort instant for a stop time (FR-005, FR-013)."""
    planned_arr = materialize_service_instant(
        service_date,
        trip.start_time,
        stop_time.arrival_offset_minutes,
    )
    planned_dep = materialize_service_instant(
        service_date,
        trip.start_time,
        stop_time.departure_offset_minutes,
    )
    arr_utc, arr_local, arr_day = planned_arr
    dep_utc, dep_local, dep_day = planned_dep
    (
        exp_arr_utc,
        exp_arr_local,
        exp_arr_day,
        exp_dep_utc,
        exp_dep_local,
        exp_dep_day,
        sort_at,
    ) = _expected_stop_instants(
        service_date=service_date,
        start_time=trip.start_time,
        arrival_offset_minutes=stop_time.arrival_offset_minutes,
        departure_offset_minutes=stop_time.departure_offset_minutes,
        operational_status=operational_status,
        delay_minutes=delay_minutes,
        planned_arrival=planned_arr,
        planned_departure=planned_dep,
    )
    return (
        {
            "arrivalTime": arr_local,
            "arrivalDayOffset": arr_day,
            "departureTime": dep_local,
            "departureDayOffset": dep_day,
            "scheduledArrivalAt": arr_utc,
            "scheduledDepartureAt": dep_utc,
            "expectedArrivalTime": exp_arr_local,
            "expectedArrivalDayOffset": exp_arr_day,
            "expectedDepartureTime": exp_dep_local,
            "expectedDepartureDayOffset": exp_dep_day,
            "expectedArrivalAt": exp_arr_utc,
            "expectedDepartureAt": exp_dep_utc,
        },
        sort_at,
    )


def _serialize_stop_time_for_date(
    trip: ScheduledTrip,
    stop_time: StopTime,
    *,
    service_date: date,
    operational_status: str,
    delay_minutes: int | None,
) -> dict[str, Any]:
    """Serialize one stop time of a trip materialized for service_date with adjusted times (FR-004, FR-013, FR-073)."""
    timing_fields, _ = _stop_time_timing_fields(
        trip,
        stop_time,
        service_date=service_date,
        operational_status=operational_status,
        delay_minutes=delay_minutes,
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
        **timing_fields,
    }


def _trip_service_window(trip: ScheduledTrip, *, service_date: date) -> tuple[datetime, datetime]:
    """Return the materialized UTC [start, end) operating window of trip on service_date."""
    start_utc, _, _ = materialize_service_instant(service_date, trip.start_time, 0)
    max_offset = max((st.departure_offset_minutes for st in trip.stop_times.all()), default=0)
    end_utc, _, _ = materialize_service_instant(service_date, trip.start_time, max_offset)
    return (start_utc, end_utc)


def _service_day_window(service_date: date) -> tuple[datetime, datetime]:
    """Return the materialized UTC [start, end) window of service_date in OPERATING_TIMEZONE."""
    day_start, _, _ = materialize_service_instant(service_date, time(0, 0), 0)
    day_end, _, _ = materialize_service_instant(service_date + timedelta(days=1), time(0, 0), 0)
    return (day_start, day_end)


def _in_time_window(
    local_time: time,
    *,
    day_offset: int = 0,
    from_time: time | None = None,
    to_time: time | None = None,
) -> bool:
    """Return True when a same-day local time falls within inclusive [from_time, to_time] bounds (FR-007)."""
    if from_time is None and to_time is None:
        return True
    if day_offset != 0:
        return False
    if from_time is not None and local_time < from_time:
        return False
    if to_time is not None and local_time > to_time:
        return False
    return True


def _load_candidate_disruptions(
    windows: Sequence[tuple[datetime, datetime]],
    *,
    clock: Clock = default_clock,
) -> list[Disruption]:
    """Fetch all non-closed disruptions overlapping the union of trip windows in one query."""
    if not windows:
        return []
    min_start = min(start for start, _ in windows)
    max_end = max(end for _, end in windows)
    if max_end <= min_start:
        max_end = min_start + timedelta(minutes=1)
    return list(list_disruptions(include_closed=False, period_from=min_start, period_to=max_end, clock=clock))


def _trip_impact(
    trip: ScheduledTrip,
    *,
    line_id: uuid.UUID,
    window: tuple[datetime, datetime],
    disruptions: Sequence[Disruption],
    clock: Clock = default_clock,
) -> tuple[str, int | None, list[dict[str, Any]]]:
    """Resolve (operationalStatus, delayMinutes, disruptions) for a trip on a service date (FR-011, FR-012)."""
    stop_ids = {st.pattern_stop.stop_id for st in trip.stop_times.all()}
    op_status, delay_minutes = resolve_trip_operational_state(
        disruptions,
        line_id=line_id,
        trip_id=trip.id,
        stop_ids=stop_ids,
        window_start=window[0],
        window_end=window[1],
    )
    summaries = resolve_trip_disruptions(
        disruptions,
        line_id=line_id,
        trip_id=trip.id,
        stop_ids=stop_ids,
        window_start=window[0],
        window_end=window[1],
        clock=clock,
    )
    return (op_status, delay_minutes, summaries)


def _serialize_trip_for_date(
    trip: ScheduledTrip,
    *,
    service_date: date,
    operational_status: str,
    delay_minutes: int | None,
    disruptions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Serialize one scheduled trip with status, disruptions, and adjusted stop times (FR-004, FR-011, FR-012, FR-013)."""
    return {
        "id": str(trip.id),
        "publicIdentifier": trip.public_identifier,
        "patternId": str(trip.pattern_id),
        "directionLabel": trip.pattern.direction_label,
        "startTime": trip.start_time.strftime("%H:%M:%S"),
        "operationalStatus": operational_status,
        "delayMinutes": delay_minutes,
        "disruptions": disruptions,
        "stopTimes": [
            _serialize_stop_time_for_date(
                trip,
                st,
                service_date=service_date,
                operational_status=operational_status,
                delay_minutes=delay_minutes,
            )
            for st in trip.stop_times.all()
        ],
    }


def trip_detail_body(trip_id: uuid.UUID, *, service_date: date, clock: Clock = default_clock) -> dict[str, Any] | None:
    """One scheduled trip on a service date (FR-009), or None when it does not exist or does not run that date.

    Uses the same resolution (published schedule and variant for the date) and the same status, delay, disruption
    and timing helpers as line_schedule_body and stop_departures_body, so the three views cannot disagree.
    """
    trip = _trip_queryset(active_only=True).select_related("variant__schedule__line").filter(id=trip_id).first()
    if trip is None:
        return None
    line = trip.variant.schedule.line
    if line.status != Line.Status.ACTIVE:
        return None
    schedule, variant = resolve_schedule_and_variant(line, service_date=service_date)
    if schedule is None or variant is None or variant.id != trip.variant_id:
        return None
    window = _trip_service_window(trip, service_date=service_date)
    disruptions = _load_candidate_disruptions([window], clock=clock)
    op_status, delay_minutes, trip_disruptions = _trip_impact(
        trip, line_id=line.id, window=window, disruptions=disruptions, clock=clock
    )
    return {
        "serviceDate": service_date.isoformat(),
        "lineId": str(line.id),
        "lineCode": line.code,
        "lineName": line.name,
        "variantCode": variant.code,
        **_serialize_trip_for_date(
            trip,
            service_date=service_date,
            operational_status=op_status,
            delay_minutes=delay_minutes,
            disruptions=trip_disruptions,
        ),
    }


def line_schedule_body(
    line: Line,
    *,
    service_date: date,
    from_time: time | None = None,
    to_time: time | None = None,
    clock: Clock = default_clock,
) -> dict[str, Any]:
    """Return resolved schedule, variant, line disruptions, and window-filtered trips (FR-004, FR-007, FR-011..013)."""
    day_start, day_end = _service_day_window(service_date)
    by_line, _ = disruption_impacts_by_target(
        line_ids=[line.id],
        period_from=day_start,
        period_to=day_end,
        clock=clock,
    )
    schedule, variant = resolve_schedule_and_variant(line, service_date=service_date)
    trips = [
        trip
        for trip in (variant.trips.all() if variant is not None else ())
        if _in_time_window(trip.start_time, from_time=from_time, to_time=to_time)
    ]
    windows = [_trip_service_window(trip, service_date=service_date) for trip in trips]
    disruptions = _load_candidate_disruptions(windows, clock=clock)
    trips_payload = []
    for trip, window in zip(trips, windows, strict=True):
        op_status, delay_minutes, trip_disruptions = _trip_impact(
            trip,
            line_id=line.id,
            window=window,
            disruptions=disruptions,
            clock=clock,
        )
        trips_payload.append(
            _serialize_trip_for_date(
                trip,
                service_date=service_date,
                operational_status=op_status,
                delay_minutes=delay_minutes,
                disruptions=trip_disruptions,
            )
        )
    return {
        "lineId": str(line.id),
        "lineCode": line.code,
        "lineName": line.name,
        "serviceDate": service_date.isoformat(),
        "disruptions": by_line.get(line.id, []),
        "schedule": schedule,
        "variant": variant,
        "trips": trips_payload,
    }


def stop_departures_body(
    stop: Stop,
    *,
    service_date: date,
    from_time: time | None = None,
    to_time: time | None = None,
    clock: Clock = default_clock,
) -> dict[str, Any]:
    """Return window-filtered stop departure board ordered by expected departure time (FR-005, FR-007, FR-011..013, A-01)."""
    day_start, day_end = _service_day_window(service_date)
    _, by_stop = disruption_impacts_by_target(
        stop_ids=[stop.id],
        period_from=day_start,
        period_to=day_end,
        clock=clock,
    )
    matches: list[tuple[Line, Schedule, ScheduleVariant, ScheduledTrip, StopTime, tuple[datetime, datetime]]] = []
    serving_lines = (
        Line.objects.filter(status=Line.Status.ACTIVE, route_patterns__pattern_stops__stop=stop)
        .distinct()
        .order_by("code", "id")
    )
    for line in serving_lines:
        schedule, variant = resolve_schedule_and_variant(line, service_date=service_date)
        if schedule is None or variant is None:
            continue
        for trip in variant.trips.all():
            trip_window: tuple[datetime, datetime] | None = None
            for stop_time in trip.stop_times.all():
                if stop_time.pattern_stop.stop_id != stop.id:
                    continue
                if from_time is not None or to_time is not None:
                    _, dep_local_str, dep_day = materialize_service_instant(
                        service_date,
                        trip.start_time,
                        stop_time.departure_offset_minutes,
                    )
                    if not _in_time_window(
                        time.fromisoformat(dep_local_str),
                        day_offset=dep_day,
                        from_time=from_time,
                        to_time=to_time,
                    ):
                        continue
                if trip_window is None:
                    trip_window = _trip_service_window(trip, service_date=service_date)
                matches.append((line, schedule, variant, trip, stop_time, trip_window))

    disruptions = _load_candidate_disruptions([item[5] for item in matches], clock=clock)
    trip_impacts: dict[uuid.UUID, tuple[str, int | None, list[dict[str, Any]]]] = {}
    rows: list[tuple[tuple[datetime, bool, str, str, int], dict[str, Any]]] = []
    for line, schedule, variant, trip, stop_time, trip_window in matches:
        if trip.id not in trip_impacts:
            trip_impacts[trip.id] = _trip_impact(
                trip,
                line_id=line.id,
                window=trip_window,
                disruptions=disruptions,
                clock=clock,
            )
        op_status, delay_minutes, trip_disruptions = trip_impacts[trip.id]
        timing_fields, sort_at = _stop_time_timing_fields(
            trip,
            stop_time,
            service_date=service_date,
            operational_status=op_status,
            delay_minutes=delay_minutes,
        )
        sort_key = (
            sort_at,
            op_status == "CANCELLED",
            line.code,
            trip.public_identifier,
            stop_time.pattern_stop.position,
        )
        rows.append(
            (
                sort_key,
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
                    **timing_fields,
                    "operationalStatus": op_status,
                    "delayMinutes": delay_minutes,
                    "disruptions": list(trip_disruptions),
                },
            )
        )
    rows.sort(key=lambda pair: pair[0])
    return {
        "stopId": str(stop.id),
        "stopCode": stop.code,
        "stopName": stop.name,
        "serviceDate": service_date.isoformat(),
        "disruptions": by_stop.get(stop.id, []),
        "departures": [item for _, item in rows],
    }
