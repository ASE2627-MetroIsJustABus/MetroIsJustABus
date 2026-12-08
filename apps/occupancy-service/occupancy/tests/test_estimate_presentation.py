import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from occupancy import services
from occupancy.models import (
    BoardingAttribution,
    BoardingObservation,
    HistoricalDemandWeight,
    TripCapacity,
    TripScheduleProjection,
)

pytestmark = [pytest.mark.django_db]


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.mark.req("FR-056")
def test_occupancy_response_presents_estimates_attribution_uncertainty_and_never_claims_over_capacity(
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    now = datetime.now(UTC)
    trip_over = uuid.uuid4()
    trip_empty = uuid.uuid4()
    trip_split_equal = uuid.uuid4()
    trip_split_hist = uuid.uuid4()
    line_a = uuid.uuid4()
    line_b = uuid.uuid4()
    stop_shared = uuid.uuid4()

    # 1. Trip with 0 boarding data -> NO_BOARDING_DATA, null estimates, attributionConfidence == NONE.
    TripScheduleProjection.objects.create(
        trip_id=trip_empty,
        line_id=line_a,
        line_code="L1",
        service_date=now.date(),
        public_identifier="L1-EMPTY",
        last_synced_at=now,
    )
    TripCapacity.objects.create(
        trip_id=trip_empty,
        service_date=now.date(),
        capacity=40,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )
    services.recalculate_trip_occupancy_estimate(trip_empty, now.date(), clock=_FixedClock(now))

    # 2. Single-candidate trip with 15 direct boardings against capacity 10 -> clamps available to 0, no overCapacity!
    TripScheduleProjection.objects.create(
        trip_id=trip_over,
        line_id=line_a,
        line_code="L3",
        service_date=now.date(),
        public_identifier="L3-1200",
        last_synced_at=now,
    )
    TripCapacity.objects.create(
        trip_id=trip_over,
        service_date=now.date(),
        capacity=10,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )
    for idx in range(15):
        obs = BoardingObservation.objects.create(
            event_id=uuid.uuid4(),
            stop_id=uuid.uuid4(),
            validated_at=now - timedelta(minutes=5, seconds=idx),
            received_at=now - timedelta(minutes=5, seconds=idx),
            attributed=True,
            allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
        )
        BoardingAttribution.objects.create(
            observation=obs,
            trip_id=trip_over,
            service_date=now.date(),
            line_id=line_a,
            weight=Decimal("1.000000"),
            attributed_boardings=Decimal("1.000000"),
        )
    services.recalculate_trip_occupancy_estimate(trip_over, now.date(), clock=_FixedClock(now))

    # 3. Shared-stop equal-share split -> COLD_START_EQUAL_SHARE_SPLIT uncertainty visible.
    dep = now + timedelta(minutes=15)
    for tid, lid, code in ((trip_split_equal, line_a, "LA"), (trip_split_hist, line_b, "LB")):
        services.sync_trip_projection(
            services.TripProjectionInput(
                trip_id=tid,
                line_id=lid,
                line_code=code,
                service_date=now.date(),
                public_identifier=f"{code}-SPLIT",
                stops=[
                    services.TripStopProjectionInput(
                        stop_id=stop_shared,
                        position=1,
                        scheduled_departure_at=dep,
                        effective_departure_at=dep,
                    )
                ],
            ),
            clock=_FixedClock(now),
        )
        TripCapacity.objects.create(
            trip_id=tid,
            service_date=now.date(),
            capacity=30,
            source=TripCapacity.Source.TRIP_OVERRIDE,
        )

    services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_shared, validated_at=now),
        clock=_FixedClock(now),
    )

    staff = staff_client(uuid.uuid4())
    service_date_str = now.date().isoformat()

    res_empty = staff.get(f"/api/occupancy/v1/staff/trips/{trip_empty}?serviceDate={service_date_str}").json()
    assert res_empty["completeness"] == "NO_BOARDING_DATA"
    assert res_empty["estimatedBoardings"] is None
    assert res_empty["estimatedAvailableCapacity"] is None
    assert res_empty["attributionConfidence"] == "NONE"
    assert res_empty["allocationModes"] == []

    res_over = staff.get(f"/api/occupancy/v1/staff/trips/{trip_over}?serviceDate={service_date_str}")
    assert res_over.status_code == 200
    body = res_over.json()
    assert body["isEstimated"] is True
    assert body["alightingTracked"] is False
    assert "alighting is not tracked" in body["estimationNote"].lower()
    assert body["capacity"] == 10
    assert body["estimatedBoardings"] == 15.0
    assert body["estimatedAvailableCapacity"] == 0
    assert body["directAttributionCount"] == 15
    assert body["splitAttributionCount"] == 0
    assert body["attributionConfidence"] == "SINGLE_CANDIDATE"
    assert "overCapacity" not in body
    assert "onboardCount" not in body

    res_split = staff.get(f"/api/occupancy/v1/staff/trips/{trip_split_equal}?serviceDate={service_date_str}").json()
    assert res_split["directAttributionCount"] == 0
    assert res_split["splitAttributionCount"] == 1
    assert res_split["allocationModes"] == ["EQUAL_SHARE"]
    assert res_split["attributionConfidence"] == "COLD_START_EQUAL_SHARE_SPLIT"

    # When historical demand weights exist for a new shared stop, attributionConfidence == HISTORICAL_DEMAND_SPLIT.
    stop_hist = uuid.uuid4()
    trip_h1 = uuid.uuid4()
    trip_h2 = uuid.uuid4()
    for tid, lid, code, w in ((trip_h1, line_a, "LA", "3.0000"), (trip_h2, line_b, "LB", "1.0000")):
        services.sync_trip_projection(
            services.TripProjectionInput(
                trip_id=tid,
                line_id=lid,
                line_code=code,
                service_date=now.date(),
                public_identifier=f"{code}-HIST",
                stops=[
                    services.TripStopProjectionInput(
                        stop_id=stop_hist,
                        position=1,
                        scheduled_departure_at=dep,
                        effective_departure_at=dep,
                    )
                ],
            ),
            clock=_FixedClock(now),
        )
        TripCapacity.objects.create(
            trip_id=tid,
            service_date=now.date(),
            capacity=30,
            source=TripCapacity.Source.TRIP_OVERRIDE,
        )
        HistoricalDemandWeight.objects.create(
            stop_id=stop_hist,
            line_id=lid,
            window_start_hour=0,
            window_end_hour=24,
            weight=Decimal(w),
        )

    services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_hist, validated_at=now),
        clock=_FixedClock(now),
    )
    res_hist = staff.get(f"/api/occupancy/v1/staff/trips/{trip_h1}?serviceDate={service_date_str}").json()
    assert res_hist["attributionConfidence"] == "HISTORICAL_DEMAND_SPLIT"
    assert res_hist["allocationModes"] == ["HISTORICAL_DEMAND"]
    assert res_hist["splitAttributionCount"] == 1
