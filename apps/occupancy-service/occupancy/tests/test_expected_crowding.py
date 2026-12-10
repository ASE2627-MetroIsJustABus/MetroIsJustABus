"""Unit, DB, N+1, privacy, and public API tests for FR-053 / A-11 expected crowding (MET-44)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from occupancy.crowding import (
    DEFAULT_CROWDING_POLICY,
    CrowdingLevel,
    CrowdingPolicy,
    classify_crowding_level,
    classify_day_type,
    compute_historical_crowding,
    get_public_expected_crowding,
    resolve_departure_hour_bucket,
    select_matching_historical_ratios,
)
from occupancy.models import (
    OccupancyEstimate,
    OperationalStatus,
    TripScheduleProjection,
    TripStopProjection,
)

FORBIDDEN_PUBLIC_FIELDS = {
    "capacity",
    "estimatedBoardings",
    "estimatedAvailableCapacity",
    "sampleCount",
    "directAttributionCount",
    "splitAttributionCount",
    "allocationModes",
    "validatorId",
    "ticketId",
}


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


def _create_trip_with_stops(
    *,
    line_id: uuid.UUID,
    service_date: date,
    first_departure_utc: datetime,
    last_synced_at: datetime,
    operational_status: str = OperationalStatus.ON_TIME,
    is_stale: bool = False,
    stop_count: int = 2,
) -> TripScheduleProjection:
    trip = TripScheduleProjection.objects.create(
        trip_id=uuid.uuid4(),
        line_id=line_id,
        line_code="L10",
        service_date=service_date,
        public_identifier=f"L10-{service_date.isoformat()}",
        operational_status=operational_status,
        is_stale=is_stale,
        last_synced_at=last_synced_at,
    )
    for pos in range(1, stop_count + 1):
        dep = first_departure_utc + timedelta(minutes=(pos - 1) * 10)
        TripStopProjection.objects.create(
            trip=trip,
            stop_id=uuid.uuid4(),
            position=pos,
            scheduled_departure_at=dep,
            effective_departure_at=dep,
        )
    return trip


def _create_estimate(
    trip: TripScheduleProjection,
    *,
    capacity: int | None,
    estimated_boardings: Decimal | None,
    completeness: str,
    as_of: datetime,
) -> OccupancyEstimate:
    return OccupancyEstimate.objects.create(
        trip_id=trip.trip_id,
        service_date=trip.service_date,
        capacity=capacity,
        estimated_boardings=estimated_boardings,
        estimated_available_capacity=(
            max(0, capacity - round(estimated_boardings))
            if capacity is not None and estimated_boardings is not None
            else None
        ),
        completeness=completeness,
        as_of=as_of,
    )


@pytest.mark.unit
@pytest.mark.req("FR-053")
@pytest.mark.parametrize(
    ("service_date", "expected"),
    [
        (date(2026, 12, 7), "WEEKDAY"),  # Monday
        (date(2026, 12, 11), "WEEKDAY"),  # Friday
        (date(2026, 12, 12), "WEEKEND"),  # Saturday
        (date(2026, 12, 13), "WEEKEND"),  # Sunday
    ],
)
def test_classify_day_type(service_date: date, expected: str) -> None:
    assert classify_day_type(service_date) == expected


@pytest.mark.unit
@pytest.mark.req("FR-053")
def test_resolve_departure_hour_bucket_uses_lisbon_dst() -> None:
    # Winter (UTC+0)
    assert resolve_departure_hour_bucket(datetime(2026, 12, 10, 8, 30, tzinfo=UTC)) == 8
    # Summer DST (UTC+1 in Europe/Lisbon)
    assert resolve_departure_hour_bucket(datetime(2026, 7, 10, 8, 30, tzinfo=UTC)) == 9


@pytest.mark.unit
@pytest.mark.req("FR-053")
@pytest.mark.parametrize(
    ("ratio", "expected"),
    [
        (0.0, CrowdingLevel.LOW),
        (0.499, CrowdingLevel.LOW),
        (0.50, CrowdingLevel.MEDIUM),
        (0.799, CrowdingLevel.MEDIUM),
        (0.80, CrowdingLevel.HIGH),
        (1.10, CrowdingLevel.HIGH),
    ],
)
def test_classify_crowding_level_thresholds(ratio: float, expected: CrowdingLevel) -> None:
    assert classify_crowding_level(ratio, DEFAULT_CROWDING_POLICY) == expected


@pytest.mark.unit
@pytest.mark.req("FR-053")
def test_compute_historical_crowding_honors_stale_cancelled_and_min_samples() -> None:
    level, _ = compute_historical_crowding(
        [0.2, 0.3, 0.4],
        is_stale=True,
        is_cancelled=False,
        policy=DEFAULT_CROWDING_POLICY,
    )
    assert level == CrowdingLevel.STALE

    level, _ = compute_historical_crowding(
        [0.2, 0.3, 0.4],
        is_stale=False,
        is_cancelled=True,
        policy=DEFAULT_CROWDING_POLICY,
    )
    assert level == CrowdingLevel.UNKNOWN

    level, _ = compute_historical_crowding(
        [0.2, 0.3],
        is_stale=False,
        is_cancelled=False,
        policy=DEFAULT_CROWDING_POLICY,
    )
    assert level == CrowdingLevel.UNKNOWN

    level, explanation = compute_historical_crowding(
        [0.50, 0.60, 0.70],
        is_stale=False,
        is_cancelled=False,
        policy=DEFAULT_CROWDING_POLICY,
    )
    assert level == CrowdingLevel.MEDIUM
    assert "alighting is not tracked" in explanation.lower()


@pytest.mark.django_db
@pytest.mark.req("FR-053")
def test_select_matching_historical_ratios_filters_window_day_type_hour_and_avoids_n_plus_1(
    django_assert_num_queries: object,
) -> None:
    line_id = uuid.uuid4()
    other_line_id = uuid.uuid4()
    target_date = date(2026, 12, 10)  # Thursday (WEEKDAY)
    now = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)

    upcoming = _create_trip_with_stops(
        line_id=line_id,
        service_date=target_date,
        first_departure_utc=datetime(2026, 12, 10, 8, 15, tzinfo=UTC),
        last_synced_at=now,
    )

    # 3 matching COMPLETE weekday 08:xx trips inside 28-day window (ratios 0.50, 0.60, 0.70 -> mean 0.60 -> MEDIUM).
    for days_ago, ratio in ((1, "50.0000"), (7, "60.0000"), (28, "70.0000")):
        hist_date = target_date - timedelta(days=days_ago)
        trip = _create_trip_with_stops(
            line_id=line_id,
            service_date=hist_date,
            first_departure_utc=datetime(hist_date.year, hist_date.month, hist_date.day, 8, 30, tzinfo=UTC),
            last_synced_at=now,
        )
        _create_estimate(
            trip,
            capacity=100,
            estimated_boardings=Decimal(ratio),
            completeness=OccupancyEstimate.Completeness.COMPLETE,
            as_of=now,
        )

    # Non-matching candidates that must be excluded:
    # 1. Outside 28-day window (29 days ago)
    too_old_date = target_date - timedelta(days=29)
    too_old = _create_trip_with_stops(
        line_id=line_id,
        service_date=too_old_date,
        first_departure_utc=datetime(too_old_date.year, too_old_date.month, too_old_date.day, 8, 10, tzinfo=UTC),
        last_synced_at=now,
    )
    _create_estimate(
        too_old,
        capacity=100,
        estimated_boardings=Decimal("99.0000"),
        completeness=OccupancyEstimate.Completeness.COMPLETE,
        as_of=now,
    )

    # 2. Weekend trip (2026-12-06 Sunday) at 08:xx
    weekend_date = date(2026, 12, 6)
    weekend_trip = _create_trip_with_stops(
        line_id=line_id,
        service_date=weekend_date,
        first_departure_utc=datetime(2026, 12, 6, 8, 10, tzinfo=UTC),
        last_synced_at=now,
    )
    _create_estimate(
        weekend_trip,
        capacity=100,
        estimated_boardings=Decimal("95.0000"),
        completeness=OccupancyEstimate.Completeness.COMPLETE,
        as_of=now,
    )

    # 3. Different departure hour (14:00) on weekday
    other_hour_date = target_date - timedelta(days=2)
    other_hour = _create_trip_with_stops(
        line_id=line_id,
        service_date=other_hour_date,
        first_departure_utc=datetime(
            other_hour_date.year, other_hour_date.month, other_hour_date.day, 14, 0, tzinfo=UTC
        ),
        last_synced_at=now,
    )
    _create_estimate(
        other_hour,
        capacity=100,
        estimated_boardings=Decimal("95.0000"),
        completeness=OccupancyEstimate.Completeness.COMPLETE,
        as_of=now,
    )

    # 4. Cancelled trip in same bucket
    cancelled_date = target_date - timedelta(days=3)
    cancelled = _create_trip_with_stops(
        line_id=line_id,
        service_date=cancelled_date,
        first_departure_utc=datetime(cancelled_date.year, cancelled_date.month, cancelled_date.day, 8, 5, tzinfo=UTC),
        last_synced_at=now,
        operational_status=OperationalStatus.CANCELLED,
    )
    _create_estimate(
        cancelled,
        capacity=100,
        estimated_boardings=Decimal("95.0000"),
        completeness=OccupancyEstimate.Completeness.COMPLETE,
        as_of=now,
    )

    # 5. NO_BOARDING_DATA trip in same bucket
    no_data_date = target_date - timedelta(days=8)
    no_data = _create_trip_with_stops(
        line_id=line_id,
        service_date=no_data_date,
        first_departure_utc=datetime(no_data_date.year, no_data_date.month, no_data_date.day, 8, 5, tzinfo=UTC),
        last_synced_at=now,
    )
    _create_estimate(
        no_data,
        capacity=100,
        estimated_boardings=None,
        completeness=OccupancyEstimate.Completeness.NO_BOARDING_DATA,
        as_of=now,
    )

    # 6. Different line in same bucket
    other_line = _create_trip_with_stops(
        line_id=other_line_id,
        service_date=target_date - timedelta(days=1),
        first_departure_utc=datetime(2026, 12, 9, 8, 5, tzinfo=UTC),
        last_synced_at=now,
    )
    _create_estimate(
        other_line,
        capacity=100,
        estimated_boardings=Decimal("95.0000"),
        completeness=OccupancyEstimate.Completeness.COMPLETE,
        as_of=now,
    )

    # Single-query candidate+first-stop annotation + single-query OccupancyEstimate fetch = 2 queries total.
    with django_assert_num_queries(2):  # type: ignore[operator]
        ratios = select_matching_historical_ratios(upcoming, 8, policy=CrowdingPolicy())

    assert sorted(ratios) == pytest.approx([0.5, 0.6, 0.7])

    result = get_public_expected_crowding(upcoming.trip_id, target_date, clock=_FixedClock(now))
    assert result.expected_crowding == CrowdingLevel.MEDIUM
    assert result.is_historical_estimate is True
    assert result.alighting_tracked is False

    public_dict = result.to_public_dict()
    assert FORBIDDEN_PUBLIC_FIELDS.isdisjoint(public_dict.keys())
    assert public_dict["computedAt"].endswith("Z")


@pytest.mark.django_db
@pytest.mark.req("FR-053")
def test_get_public_expected_crowding_handles_unknown_stale_and_cancelled() -> None:
    line_id = uuid.uuid4()
    target_date = date(2026, 12, 10)
    now = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)

    # Unknown trip -> UNKNOWN
    missing = get_public_expected_crowding(uuid.uuid4(), target_date, clock=_FixedClock(now))
    assert missing.expected_crowding == CrowdingLevel.UNKNOWN

    # Stale by flag -> STALE
    stale_flagged = _create_trip_with_stops(
        line_id=line_id,
        service_date=target_date,
        first_departure_utc=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        last_synced_at=now,
        is_stale=True,
    )
    assert get_public_expected_crowding(
        stale_flagged.trip_id, target_date, clock=_FixedClock(now)
    ).expected_crowding == (CrowdingLevel.STALE)

    # Stale by expired sync age (> 60m) -> STALE
    stale_aged = _create_trip_with_stops(
        line_id=line_id,
        service_date=target_date,
        first_departure_utc=datetime(2026, 12, 10, 10, 0, tzinfo=UTC),
        last_synced_at=now - timedelta(minutes=90),
    )
    assert get_public_expected_crowding(stale_aged.trip_id, target_date, clock=_FixedClock(now)).expected_crowding == (
        CrowdingLevel.STALE
    )

    # Cancelled -> UNKNOWN
    cancelled = _create_trip_with_stops(
        line_id=line_id,
        service_date=target_date,
        first_departure_utc=datetime(2026, 12, 10, 11, 0, tzinfo=UTC),
        last_synced_at=now,
        operational_status=OperationalStatus.CANCELLED,
    )
    assert get_public_expected_crowding(cancelled.trip_id, target_date, clock=_FixedClock(now)).expected_crowding == (
        CrowdingLevel.UNKNOWN
    )


@pytest.mark.django_db
@pytest.mark.req("FR-053")
def test_public_expected_crowding_endpoint_allows_visitor_and_passenger_parity_without_leaking_counts(
    monkeypatch: pytest.MonkeyPatch,
    passenger_client: Callable[[uuid.UUID], APIClient],
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    now = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
    monkeypatch.setattr("occupancy.api.views.default_clock", _FixedClock(now))

    line_id = uuid.uuid4()
    target_date = date(2026, 12, 10)
    upcoming = _create_trip_with_stops(
        line_id=line_id,
        service_date=target_date,
        first_departure_utc=datetime(2026, 12, 10, 8, 15, tzinfo=UTC),
        last_synced_at=now,
    )
    for days_ago, boardings in ((1, "85.0000"), (7, "90.0000"), (14, "95.0000")):
        hist_date = target_date - timedelta(days=days_ago)
        hist = _create_trip_with_stops(
            line_id=line_id,
            service_date=hist_date,
            first_departure_utc=datetime(hist_date.year, hist_date.month, hist_date.day, 8, 10, tzinfo=UTC),
            last_synced_at=now,
        )
        _create_estimate(
            hist,
            capacity=100,
            estimated_boardings=Decimal(boardings),
            completeness=OccupancyEstimate.Completeness.COMPLETE,
            as_of=now,
        )

    url = f"/api/occupancy/v1/trips/{upcoming.trip_id}/expected-crowding?serviceDate={target_date.isoformat()}"
    visitor = APIClient()
    passenger = passenger_client(uuid.uuid4())
    staff = staff_client(uuid.uuid4())

    visitor_resp = visitor.get(url)
    passenger_resp = passenger.get(url)

    assert visitor_resp.status_code == 200
    assert passenger_resp.status_code == 200
    assert visitor_resp.json() == passenger_resp.json()

    body = visitor_resp.json()
    assert set(body.keys()) == {
        "tripId",
        "serviceDate",
        "lineId",
        "expectedCrowding",
        "basis",
        "isHistoricalEstimate",
        "alightingTracked",
        "explanation",
        "computedAt",
    }
    assert FORBIDDEN_PUBLIC_FIELDS.isdisjoint(body.keys())
    assert body["expectedCrowding"] == "HIGH"
    assert body["isHistoricalEstimate"] is True
    assert body["alightingTracked"] is False
    assert body["computedAt"].endswith("Z")

    # Missing serviceDate -> 400 VALIDATION_ERROR
    bad_resp = visitor.get(f"/api/occupancy/v1/trips/{upcoming.trip_id}/expected-crowding")
    assert bad_resp.status_code == 400
    assert "error" in bad_resp.json()

    # Unknown trip -> 200 UNKNOWN (never LOW / 0)
    unknown_resp = visitor.get(
        f"/api/occupancy/v1/trips/{uuid.uuid4()}/expected-crowding?serviceDate={target_date.isoformat()}"
    )
    assert unknown_resp.status_code == 200
    assert unknown_resp.json()["expectedCrowding"] == "UNKNOWN"

    # Existing staff endpoint stays staff-only
    staff_url = f"/api/occupancy/v1/staff/trips/{upcoming.trip_id}?serviceDate={target_date.isoformat()}"
    assert visitor.get(staff_url).status_code == 401
    assert passenger.get(staff_url).status_code == 403
    # Staff trip projection exists without OccupancyEstimate row yet -> 404 or 200 only for staff, never 401/403
    assert staff.get(staff_url).status_code in {200, 404}
