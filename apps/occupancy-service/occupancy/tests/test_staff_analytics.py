import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from occupancy import services
from occupancy.models import TripCapacity

pytestmark = [pytest.mark.django_db]


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.mark.req("FR-052")
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-033")
def test_staff_usage_analytics_reconcile_boardings_unattributed_zero_boarding_trips_periods_and_lisbon_dst(
    staff_client: Callable[[uuid.UUID], APIClient],
    passenger_client: Callable[[uuid.UUID], APIClient],
) -> None:
    base = datetime(2026, 1, 15, 8, 0, tzinfo=UTC)
    finalized_sync_clock = _FixedClock(datetime(2026, 1, 16, 1, 0, tzinfo=UTC))
    stop_a = uuid.uuid4()
    stop_b = uuid.uuid4()
    stop_unserved = uuid.uuid4()
    line_1 = uuid.uuid4()

    trip_peak = uuid.uuid4()
    trip_offpeak = uuid.uuid4()
    trip_unboarded = uuid.uuid4()

    dep_peak = base + timedelta(minutes=30)
    dep_offpeak = base + timedelta(hours=3, minutes=30)
    dep_unboarded = base + timedelta(hours=5)

    for tid, stop_id, dep, code, cap in (
        (trip_peak, stop_a, dep_peak, "L1-0830", 40),
        (trip_offpeak, stop_b, dep_offpeak, "L1-1130", 50),
        (trip_unboarded, stop_b, dep_unboarded, "L1-1300", 60),
    ):
        services.sync_trip_projection(
            services.TripProjectionInput(
                trip_id=tid,
                line_id=line_1,
                line_code="L1",
                service_date=base.date(),
                public_identifier=code,
                stops=[
                    services.TripStopProjectionInput(
                        stop_id=stop_id,
                        position=1,
                        scheduled_departure_at=dep,
                        effective_departure_at=dep,
                    )
                ],
            ),
            clock=finalized_sync_clock,
        )
        TripCapacity.objects.create(
            trip_id=tid,
            service_date=base.date(),
            capacity=cap,
            source=TripCapacity.Source.TRIP_OVERRIDE,
        )
        services.recalculate_trip_occupancy_estimate(tid, base.date(), clock=finalized_sync_clock)

    # 3 boardings at stop_a during winter 08:xx Lisbon (08:00, 08:05, 08:25 UTC) -> attributed to trip_peak
    events_stop_a = [base, base + timedelta(minutes=5), base + timedelta(minutes=25)]
    for idx, t in enumerate(events_stop_a):
        ev_id = uuid.uuid4()
        services.attribute_boarding_event(
            services.BoardingEventInput(event_id=ev_id, stop_id=stop_a, validated_at=t),
            clock=_FixedClock(t),
        )
        if idx == 0:
            # Duplicate delivery must not alter any staff analytics aggregate (FR-055).
            services.attribute_boarding_event(
                services.BoardingEventInput(event_id=ev_id, stop_id=stop_a, validated_at=t),
                clock=_FixedClock(t),
            )

    # 1 boarding at stop_b at 11:10 UTC -> attributed to trip_offpeak
    t_off = base + timedelta(hours=3, minutes=10)
    services.attribute_boarding_event(
        services.BoardingEventInput(event_id=uuid.uuid4(), stop_id=stop_b, validated_at=t_off),
        clock=_FixedClock(t_off),
    )

    # 1 unattributed boarding during summer DST: 2026-07-15 07:30 UTC == 08:30 Europe/Lisbon (WEST, UTC+1)!
    t_summer_0830_lisbon = datetime(2026, 7, 15, 7, 30, tzinfo=UTC)
    services.attribute_boarding_event(
        services.BoardingEventInput(
            event_id=uuid.uuid4(),
            stop_id=stop_unserved,
            validated_at=t_summer_0830_lisbon,
        ),
        clock=_FixedClock(t_summer_0830_lisbon),
    )

    # Access control checks (FR-101)
    assert APIClient().get("/api/occupancy/v1/staff/usage/stops").status_code == 401
    assert passenger_client(uuid.uuid4()).get("/api/occupancy/v1/staff/usage/stops").status_code == 403
    assert passenger_client(uuid.uuid4()).get("/api/occupancy/v1/staff/usage/trips").status_code == 403
    assert passenger_client(uuid.uuid4()).get("/api/occupancy/v1/staff/usage/peaks").status_code == 403

    staff = staff_client(uuid.uuid4())

    # Invalid inverted period (to < from) returns 400 VALIDATION_ERROR.
    bad_period = staff.get(
        "/api/occupancy/v1/staff/usage/trips",
        {"from": (base + timedelta(hours=2)).isoformat(), "to": base.isoformat()},
    )
    assert bad_period.status_code == 400

    # 1. All-time dataset reconciliation across stops, trips (including unattributed + unboarded), and Lisbon peaks.
    stops_all = staff.get("/api/occupancy/v1/staff/usage/stops").json()
    assert stops_all["isEstimated"] is True
    assert stops_all["alightingTracked"] is False
    by_stop = {row["stopId"]: row for row in stops_all["items"]}
    assert by_stop[str(stop_a)]["boardings"] == 3
    assert by_stop[str(stop_a)]["attributedBoardings"] == 3
    assert by_stop[str(stop_a)]["unattributedBoardings"] == 0
    assert by_stop[str(stop_unserved)]["boardings"] == 1
    assert by_stop[str(stop_unserved)]["unattributedBoardings"] == 1

    trips_all = staff.get("/api/occupancy/v1/staff/usage/trips").json()
    assert trips_all["basis"] == "ALL_TIME"
    assert trips_all["totalEntranceBoardings"] == 5
    assert trips_all["attributedBoardings"] == 4
    assert trips_all["unattributedBoardings"] == 1
    items = trips_all["items"]
    assert [row["tripId"] for row in items] == [str(trip_peak), str(trip_offpeak), str(trip_unboarded)]
    assert items[0]["capacity"] == 40
    assert Decimal(str(items[0]["estimatedBoardings"])) == Decimal("3.0")
    assert items[0]["estimatedAvailableCapacity"] == 37
    assert items[1]["capacity"] == 50
    assert Decimal(str(items[1]["estimatedBoardings"])) == Decimal("1.0")
    assert items[1]["estimatedAvailableCapacity"] == 49
    # Unboarded trip is listed with NO_BOARDING_DATA and null estimates!
    assert items[2]["capacity"] == 60
    assert items[2]["estimatedBoardings"] is None
    assert items[2]["estimatedAvailableCapacity"] is None
    assert items[2]["completeness"] == "NO_BOARDING_DATA"
    # Sum of attributed trip boardings reconciles with attributedBoardings (3 + 1 == 4; 4 + 1 unattributed == 5).
    attributed_sum = sum(Decimal(str(r["estimatedBoardings"])) for r in items if r["estimatedBoardings"] is not None)
    assert attributed_sum == Decimal(str(trips_all["attributedBoardings"]))

    # 2. Peak hours grouped in SQL by Europe/Lisbon hour:
    #    3 winter 08:xx UTC taps + 1 summer 07:30 UTC (08:30 Lisbon WEST) tap BOTH group into Lisbon hour 8 (= 4)!
    peaks_all = staff.get("/api/occupancy/v1/staff/usage/peaks").json()
    assert peaks_all["operatingTimezone"] == "Europe/Lisbon"
    assert peaks_all["items"][0] == {"hour": 8, "boardings": 4}
    assert peaks_all["items"][1] == {"hour": 11, "boardings": 1}

    # 3. Narrow period filter [08:00, 08:10] excludes the 08:25 tap on trip_peak, the 11:10 tap, and the July tap:
    #    trip_peak shows 2.0 boardings and PERIOD-consistent estimatedAvailableCapacity = 40 - 2 = 38 (not 37!).
    narrow_params = {
        "from": base.isoformat(),
        "to": (base + timedelta(minutes=10)).isoformat(),
    }
    trips_narrow = staff.get("/api/occupancy/v1/staff/usage/trips", narrow_params).json()
    assert trips_narrow["basis"] == "PERIOD"
    assert trips_narrow["totalEntranceBoardings"] == 2
    assert trips_narrow["attributedBoardings"] == 2
    assert trips_narrow["unattributedBoardings"] == 0
    narrow_by_id = {r["tripId"]: r for r in trips_narrow["items"]}
    assert narrow_by_id[str(trip_peak)]["estimatedBoardings"] == 2.0
    assert narrow_by_id[str(trip_peak)]["estimatedAvailableCapacity"] == 38
    assert narrow_by_id[str(trip_peak)]["basis"] == "PERIOD"
    assert narrow_by_id[str(trip_offpeak)]["estimatedBoardings"] is None

    stops_narrow = staff.get("/api/occupancy/v1/staff/usage/stops", narrow_params).json()
    assert stops_narrow["items"] == [
        {"stopId": str(stop_a), "boardings": 2, "attributedBoardings": 2, "unattributedBoardings": 0}
    ]
    peaks_narrow = staff.get("/api/occupancy/v1/staff/usage/peaks", narrow_params).json()
    assert peaks_narrow["items"] == [{"hour": 8, "boardings": 2}]
