"""Tests for date-based schedule variant selection and A-01 precedence (FR-006, A-01).

Precedence rule recorded per A-01:
When a calendar date matches both a WEEKLY variant and a special operating condition,
the system strictly applies: SPECIAL_DATE > HOLIDAY > WEEKLY, with no fallback
invention when no variant matches and same-tier overlap rejection under FR-074.
"""

import uuid
from datetime import UTC, date, datetime, time

import pytest
from rest_framework.test import APIClient

from network.models import Line, RoutePattern, Stop
from network.services import set_line_pattern_stops
from schedules.models import Schedule, ScheduleVariant
from schedules.selectors import resolve_schedule_and_variant, resolve_service_date
from schedules.services import (
    ScheduleVariantOverlapError,
    StopTimeSpec,
    VariantSpec,
    add_schedule_variant,
    create_holiday,
    create_schedule,
    create_scheduled_trip,
    deactivate_holiday,
    deactivate_schedule_variant,
    publish_schedule,
    revise_schedule,
)


class _FixedClock:
    """Deterministic clock stub for testing default serviceDate resolution in OPERATING_TIMEZONE."""

    def __init__(self, instant: datetime) -> None:
        self._instant = instant

    def now(self) -> datetime:
        """Return the fixed UTC instant."""
        return self._instant


def _line_schedule_url(line_id: uuid.UUID) -> str:
    """Build the public line schedule endpoint URL."""
    return f"/api/core/v1/lines/{line_id}/schedule"


def _stop_departures_url(stop_id: uuid.UUID) -> str:
    """Build the public stop departures endpoint URL."""
    return f"/api/core/v1/stops/{stop_id}/departures"


def _create_line_with_pattern() -> tuple[Line, RoutePattern, list[Stop], list[uuid.UUID]]:
    """Create an active line with two stops and one outbound route pattern."""
    line = Line.objects.create(code="L-FR006", name="Variant Resolution Line")
    origin = Stop.objects.create(code="FR6-A", name="Central")
    terminus = Stop.objects.create(code="FR6-B", name="Harbor")
    pattern = set_line_pattern_stops(
        line,
        direction_label="Outbound",
        stop_ids=[origin.id, terminus.id],
    )
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    return (line, pattern, [origin, terminus], pattern_stop_ids)


def _add_single_trip(
    schedule: Schedule,
    variant: ScheduleVariant,
    *,
    pattern: RoutePattern,
    pattern_stop_ids: list[uuid.UUID],
    public_identifier: str,
    start_time: time,
) -> None:
    """Attach one two-stop scheduled trip to a draft schedule variant."""
    create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier=public_identifier,
        start_time=start_time,
        stop_times=[
            StopTimeSpec(pattern_stop_id=pattern_stop_ids[0], arrival_offset_minutes=0, departure_offset_minutes=0),
            StopTimeSpec(pattern_stop_id=pattern_stop_ids[1], arrival_offset_minutes=15, departure_offset_minutes=15),
        ],
    )


def _assert_public_variant_and_trip(
    client: APIClient,
    *,
    line_id: uuid.UUID,
    stop_id: uuid.UUID,
    service_date: str,
    expected_variant_code: str,
    expected_trip_id: str,
) -> None:
    """Assert both public schedule and stop-departure endpoints resolve the expected variant and trip."""
    schedule_resp = client.get(f"{_line_schedule_url(line_id)}?serviceDate={service_date}")
    assert schedule_resp.status_code == 200
    schedule_body = schedule_resp.json()
    assert schedule_body["serviceDate"] == service_date
    assert schedule_body["variant"]["code"] == expected_variant_code
    assert [t["publicIdentifier"] for t in schedule_body["trips"]] == [expected_trip_id]

    departures_resp = client.get(f"{_stop_departures_url(stop_id)}?serviceDate={service_date}")
    assert departures_resp.status_code == 200
    departures_body = departures_resp.json()
    assert departures_body["serviceDate"] == service_date
    assert [(d["variantCode"], d["publicIdentifier"]) for d in departures_body["departures"]] == [
        (expected_variant_code, expected_trip_id)
    ]


@pytest.mark.django_db
@pytest.mark.req("FR-006")
def test_requested_date_selects_weekday_holiday_and_special_date_by_a01_precedence() -> None:
    """Verify public schedule/departure consultation obeys A-01 precedence across all variant tiers."""
    line, pattern, stops, pattern_stop_ids = _create_line_with_pattern()
    origin_stop = stops[0]

    # Active calendar holidays: Tuesday 2026-12-08 (Immaculate Conception) & Friday 2026-12-25 (Christmas).
    dec8_holiday = create_holiday(service_date=date(2026, 12, 8), name="Immaculate Conception")
    create_holiday(service_date=date(2026, 12, 25), name="Christmas Day")

    schedule = create_schedule(
        line=line,
        name="December Variant Timetable",
        valid_from=date(2026, 12, 1),
        valid_to=date(2026, 12, 31),
        variants=[
            VariantSpec(
                code="WEEKDAYS",
                name="Ordinary Weekdays",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[1, 2, 3, 4, 5],
            ),
            VariantSpec(
                code="SAT",
                name="Saturday",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[6],
            ),
            VariantSpec(
                code="HOL",
                name="Public Holiday",
                condition_type=ScheduleVariant.ConditionType.HOLIDAY,
            ),
            VariantSpec(
                code="XMAS",
                name="Christmas Special",
                condition_type=ScheduleVariant.ConditionType.SPECIAL_DATE,
                start_date=date(2026, 12, 25),
                end_date=date(2026, 12, 26),
            ),
            VariantSpec(
                code="NYE",
                name="New Year's Eve Single-Day Special",
                condition_type=ScheduleVariant.ConditionType.SPECIAL_DATE,
                start_date=date(2026, 12, 31),
                end_date=date(2026, 12, 31),
            ),
        ],
    )
    variants = {v.code: v for v in schedule.variants.all()}
    _add_single_trip(
        schedule,
        variants["WEEKDAYS"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="WK-0800",
        start_time=time(8, 0),
    )
    _add_single_trip(
        schedule,
        variants["SAT"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="SAT-0900",
        start_time=time(9, 0),
    )
    _add_single_trip(
        schedule,
        variants["HOL"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="HOL-1000",
        start_time=time(10, 0),
    )
    _add_single_trip(
        schedule,
        variants["XMAS"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="XMAS-1100",
        start_time=time(11, 0),
    )
    _add_single_trip(
        schedule,
        variants["NYE"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="NYE-1200",
        start_time=time(12, 0),
    )
    publish_schedule(schedule)

    anonymous = APIClient()

    # 1. Ordinary Monday (2026-12-07) selects WEEKLY Weekdays.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-07",
        expected_variant_code="WEEKDAYS",
        expected_trip_id="WK-0800",
    )

    # 2. Precedence rule (A-01): HOLIDAY > WEEKLY when Tuesday 2026-12-08 matches both.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-08",
        expected_variant_code="HOL",
        expected_trip_id="HOL-1000",
    )

    # 3. Precedence rule (A-01): SPECIAL_DATE > HOLIDAY > WEEKLY when Friday 2026-12-25 matches all three.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-25",
        expected_variant_code="XMAS",
        expected_trip_id="XMAS-1100",
    )

    # 4. Bounded SPECIAL_DATE range overrides Saturday WEEKLY on 2026-12-26.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-26",
        expected_variant_code="XMAS",
        expected_trip_id="XMAS-1100",
    )

    # 5. Single-day SPECIAL_DATE overrides Thursday WEEKLY on 2026-12-31.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-31",
        expected_variant_code="NYE",
        expected_trip_id="NYE-1200",
    )

    # 6. Ordinary Saturday (2026-12-12) selects WEEKLY Saturday.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-12",
        expected_variant_code="SAT",
        expected_trip_id="SAT-0900",
    )

    # 7. Sunday (2026-12-13) has no matching variant -> no fallback invention.
    sunday_schedule = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate=2026-12-13")
    assert sunday_schedule.status_code == 200
    assert sunday_schedule.json()["schedule"]["id"] == str(schedule.id)
    assert sunday_schedule.json()["variant"] is None
    assert sunday_schedule.json()["trips"] == []
    sunday_departures = anonymous.get(f"{_stop_departures_url(origin_stop.id)}?serviceDate=2026-12-13")
    assert sunday_departures.status_code == 200
    assert sunday_departures.json()["departures"] == []

    # 8. Date outside schedule validity window returns no schedule, variant, or departures.
    outside_schedule = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate=2027-01-04")
    assert outside_schedule.status_code == 200
    assert outside_schedule.json()["schedule"] is None
    assert outside_schedule.json()["variant"] is None
    assert outside_schedule.json()["trips"] == []

    # 9. Deactivating calendar holiday reverts Tuesday 2026-12-08 back to WEEKLY Weekdays.
    deactivate_holiday(dec8_holiday)
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-12-08",
        expected_variant_code="WEEKDAYS",
        expected_trip_id="WK-0800",
    )


@pytest.mark.django_db
@pytest.mark.req("FR-006")
def test_explicit_holiday_dates_and_inactive_higher_tier_variants() -> None:
    """Verify explicit holidayDates matching and confirm inactive higher-tier variants never shadow WEEKLY."""
    line, pattern, stops, pattern_stop_ids = _create_line_with_pattern()
    origin_stop = stops[0]

    schedule = create_schedule(
        line=line,
        name="Explicit Holiday & Inactive Override",
        valid_from=date(2026, 5, 1),
        valid_to=date(2026, 5, 31),
        variants=[
            VariantSpec(
                code="WKDAY",
                name="Weekdays",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[1, 2, 3, 4, 5],
            ),
            VariantSpec(
                code="HOL-EXP",
                name="Explicit Holiday Dates",
                condition_type=ScheduleVariant.ConditionType.HOLIDAY,
                holiday_dates=[date(2026, 5, 1)],
            ),
            VariantSpec(
                code="SPEC-MAY1",
                name="May Day Special",
                condition_type=ScheduleVariant.ConditionType.SPECIAL_DATE,
                start_date=date(2026, 5, 1),
                end_date=date(2026, 5, 1),
            ),
        ],
    )
    variants = {v.code: v for v in schedule.variants.all()}
    _add_single_trip(
        schedule,
        variants["WKDAY"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="WK-0700",
        start_time=time(7, 0),
    )
    _add_single_trip(
        schedule,
        variants["HOL-EXP"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="HOL-0930",
        start_time=time(9, 30),
    )
    _add_single_trip(
        schedule,
        variants["SPEC-MAY1"],
        pattern=pattern,
        pattern_stop_ids=pattern_stop_ids,
        public_identifier="SPEC-1030",
        start_time=time(10, 30),
    )
    publish_schedule(schedule)

    anonymous = APIClient()

    # Precedence rule (A-01): SPECIAL_DATE > explicit HOLIDAY > WEEKLY on Friday 2026-05-01.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-05-01",
        expected_variant_code="SPEC-MAY1",
        expected_trip_id="SPEC-1030",
    )

    # Monday 2026-05-04 is not in explicit holidayDates -> WEEKLY Weekdays applies.
    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-05-04",
        expected_variant_code="WKDAY",
        expected_trip_id="WK-0700",
    )

    # Revise and deactivate SPECIAL_DATE -> explicit HOLIDAY wins over WEEKLY on 2026-05-01.
    rev2 = revise_schedule(schedule)
    rev2_spec = rev2.variants.get(code="SPEC-MAY1")
    deactivate_schedule_variant(rev2, rev2_spec)
    publish_schedule(rev2, supersede_existing=True)

    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-05-01",
        expected_variant_code="HOL-EXP",
        expected_trip_id="HOL-0930",
    )

    # Revise and deactivate explicit HOLIDAY -> WEEKLY applies cleanly on 2026-05-01.
    rev3 = revise_schedule(rev2)
    rev3_hol = rev3.variants.get(code="HOL-EXP")
    deactivate_schedule_variant(rev3, rev3_hol)
    publish_schedule(rev3, supersede_existing=True)

    _assert_public_variant_and_trip(
        anonymous,
        line_id=line.id,
        stop_id=origin_stop.id,
        service_date="2026-05-01",
        expected_variant_code="WKDAY",
        expected_trip_id="WK-0700",
    )


@pytest.mark.django_db
@pytest.mark.req("FR-006")
def test_ambiguous_same_tier_variants_rejected_and_service_date_defaults_or_validates() -> None:
    """Verify same-tier variant ambiguity is rejected under A-01/FR-074 and serviceDate defaults/validates."""
    line, _, _, _ = _create_line_with_pattern()

    schedule = create_schedule(
        line=line,
        name="Ambiguity Guard Schedule",
        valid_from=date(2026, 7, 1),
        valid_to=date(2026, 7, 31),
        variants=[
            VariantSpec(
                code="MON-FRI",
                name="Mon to Fri",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[1, 2, 3, 4, 5],
            ),
            VariantSpec(
                code="SPEC-RANGE",
                name="Festival Week",
                condition_type=ScheduleVariant.ConditionType.SPECIAL_DATE,
                start_date=date(2026, 7, 10),
                end_date=date(2026, 7, 12),
            ),
        ],
    )

    # Same-tier WEEKLY ambiguity (overlapping Friday=5) must be rejected.
    with pytest.raises(ScheduleVariantOverlapError):
        add_schedule_variant(
            schedule,
            VariantSpec(
                code="FRI-SUN",
                name="Fri to Sun",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[5, 6, 7],
            ),
        )

    # Same-tier SPECIAL_DATE ambiguity (overlapping 2026-07-12) must be rejected.
    with pytest.raises(ScheduleVariantOverlapError):
        add_schedule_variant(
            schedule,
            VariantSpec(
                code="SPEC-OVERLAP",
                name="Overlap Day",
                condition_type=ScheduleVariant.ConditionType.SPECIAL_DATE,
                start_date=date(2026, 7, 12),
                end_date=date(2026, 7, 13),
            ),
        )

    publish_schedule(schedule)

    # Precedence rule (A-01): SPECIAL_DATE wins over WEEKLY on Friday 2026-07-10.
    resolved_schedule, resolved_variant = resolve_schedule_and_variant(line, service_date=date(2026, 7, 10))
    assert resolved_schedule == schedule
    assert resolved_variant is not None
    assert resolved_variant.code == "SPEC-RANGE"

    # Omitted serviceDate resolves in OPERATING_TIMEZONE (23:30 UTC in July is next day in Europe/Lisbon).
    summer_clock = _FixedClock(datetime(2026, 7, 9, 23, 30, tzinfo=UTC))
    assert resolve_service_date(None, clock=summer_clock) == date(2026, 7, 10)

    # Invalid serviceDate query parameter returns HTTP 400.
    anonymous = APIClient()
    bad_query = anonymous.get(f"{_line_schedule_url(line.id)}?serviceDate=not-a-date")
    assert bad_query.status_code == 400
