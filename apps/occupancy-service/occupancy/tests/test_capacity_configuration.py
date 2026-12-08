import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.db import connection, connections
from rest_framework.test import APIClient

from occupancy import services
from occupancy.exceptions import InvalidCapacityError, TripOccupancyNotFound
from occupancy.models import (
    BoardingAttribution,
    BoardingObservation,
    OccupancyEstimate,
    StaffAuditLog,
    TripCapacity,
    VehicleTypeCapacity,
)

pytestmark = [pytest.mark.django_db]


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.mark.req("FR-054")
@pytest.mark.req("FR-101")
@pytest.mark.req("FR-103")
@pytest.mark.req("NFR-057")
def test_staff_can_configure_vehicle_type_and_trip_override_preserving_past_snapshots(
    staff_client: Callable[[uuid.UUID], APIClient],
    passenger_client: Callable[[uuid.UUID], APIClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    past_now = datetime(2026, 1, 5, 11, 0, tzinfo=UTC)
    now = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
    monkeypatch.setattr("occupancy.api.views.default_clock", _FixedClock(now))
    staff_id = uuid.uuid4()
    line_id = uuid.uuid4()
    trip_past_id = uuid.uuid4()
    trip_default_id = uuid.uuid4()
    trip_override_id = uuid.uuid4()

    # Historical trip from 2026-01-05 configured when ARTICULATED had capacity 90.
    services.set_vehicle_type_capacity("ARTICULATED", capacity=90, actor_id=staff_id, clock=_FixedClock(past_now))
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_past_id,
            line_id=line_id,
            line_code="L2",
            service_date=date(2026, 1, 5),
            public_identifier="L2-PAST",
            vehicle_type_code="ARTICULATED",
        ),
        clock=_FixedClock(past_now),
    )
    est_past = OccupancyEstimate.objects.get(trip_id=trip_past_id, service_date=date(2026, 1, 5))
    assert est_past.capacity == 90

    # Current/future trips on 2026-12-07 and a recurring trip_id on 2026-12-08.
    service_day = date(2026, 12, 7)
    next_day = date(2026, 12, 8)
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_default_id,
            line_id=line_id,
            line_code="L2",
            service_date=service_day,
            public_identifier="L2-1100",
            vehicle_type_code="ARTICULATED",
        ),
        clock=_FixedClock(now),
    )
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_override_id,
            line_id=line_id,
            line_code="L2",
            service_date=service_day,
            public_identifier="L2-1130",
            vehicle_type_code="ARTICULATED",
        ),
        clock=_FixedClock(now),
    )
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_override_id,
            line_id=line_id,
            line_code="L2",
            service_date=next_day,
            public_identifier="L2-1130",
            vehicle_type_code="ARTICULATED",
        ),
        clock=_FixedClock(now),
    )

    # Unauthenticated and passenger requests are denied (FR-101).
    assert (
        APIClient()
        .put("/api/occupancy/v1/staff/vehicle-types/ARTICULATED", {"capacity": 85}, format="json")
        .status_code
        == 401
    )
    assert (
        passenger_client(uuid.uuid4())
        .put("/api/occupancy/v1/staff/vehicle-types/ARTICULATED", {"capacity": 85}, format="json")
        .status_code
        == 403
    )
    assert (
        passenger_client(uuid.uuid4())
        .put(
            f"/api/occupancy/v1/staff/trips/{trip_override_id}/capacity?serviceDate={service_day.isoformat()}",
            {"capacity": 72},
            format="json",
        )
        .status_code
        == 403
    )

    staff = staff_client(staff_id)

    # 1. Configure per-trip override -> takes precedence over vehicle type default for that service_date only.
    ovr_res = staff.put(
        f"/api/occupancy/v1/staff/trips/{trip_override_id}/capacity?serviceDate={service_day.isoformat()}",
        {"capacity": 72},
        format="json",
    )
    assert ovr_res.status_code == 200
    assert ovr_res.json()["tripId"] == str(trip_override_id)
    assert ovr_res.json()["serviceDate"] == service_day.isoformat()
    assert ovr_res.json()["capacity"] == 72
    assert ovr_res.json()["source"] == TripCapacity.Source.TRIP_OVERRIDE

    # 2. Update vehicle type default capacity from 90 to 40:
    #    - current non-overridden trip (including recurring trip_override_id on next_day) updates to 40
    #    - overridden (trip_override_id, service_day) stays at 72
    #    - past 2026-01-05 trip stays at 90 AND keeps 90 even on later recalculation!
    veh_res = staff.put("/api/occupancy/v1/staff/vehicle-types/ARTICULATED", {"capacity": 40}, format="json")
    assert veh_res.status_code == 200
    assert veh_res.json()["capacity"] == 40
    assert veh_res.json()["version"] == 2

    est_default = OccupancyEstimate.objects.get(trip_id=trip_default_id, service_date=service_day)
    est_override = OccupancyEstimate.objects.get(trip_id=trip_override_id, service_date=service_day)
    est_next_day = OccupancyEstimate.objects.get(trip_id=trip_override_id, service_date=next_day)
    est_past.refresh_from_db()
    assert est_default.capacity == 40
    assert est_default.capacity_source == TripCapacity.Source.VEHICLE_TYPE
    assert est_override.capacity == 72
    assert est_override.capacity_source == TripCapacity.Source.TRIP_OVERRIDE
    assert est_next_day.capacity == 40
    assert est_next_day.capacity_source == TripCapacity.Source.VEHICLE_TYPE
    assert est_past.capacity == 90
    assert est_past.capacity_source == TripCapacity.Source.VEHICLE_TYPE

    # Even if a late boarding attribution recalculates the past 2026-01-05 trip, its 90 snapshot is preserved.
    obs = BoardingObservation.objects.create(
        event_id=uuid.uuid4(),
        stop_id=uuid.uuid4(),
        validated_at=past_now,
        received_at=now,
        attributed=True,
        allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
    )
    BoardingAttribution.objects.create(
        observation=obs,
        trip_id=trip_past_id,
        service_date=date(2026, 1, 5),
        line_id=line_id,
        weight=Decimal("1.000000"),
        attributed_boardings=Decimal("1.000000"),
    )
    est_past_after = services.recalculate_trip_occupancy_estimate(
        trip_past_id,
        date(2026, 1, 5),
        clock=_FixedClock(now),
    )
    assert est_past_after.capacity == 90
    assert est_past_after.estimated_available_capacity == 89

    # 3. List vehicle types shows configured definition.
    list_res = staff.get("/api/occupancy/v1/staff/vehicle-types")
    assert list_res.status_code == 200
    assert [v["vehicleTypeCode"] for v in list_res.json()["results"]] == ["ARTICULATED"]
    assert list_res.json()["results"][0]["capacity"] == 40

    # 4. Audit records created for every staff capacity change with accurate previousCapacity (NFR-057).
    audits = list(StaffAuditLog.objects.filter(actor_id=staff_id).order_by("created_at"))
    assert len(audits) == 3
    assert audits[0].changes == {"previousCapacity": None, "capacity": 90, "version": 1}
    assert audits[1].changes == {
        "serviceDate": service_day.isoformat(),
        "previousCapacity": None,
        "capacity": 72,
        "version": 1,
    }
    assert audits[2].changes == {"previousCapacity": 90, "capacity": 40, "version": 2}


@pytest.mark.req("FR-054")
def test_invalid_capacity_and_vehicle_code_inputs_are_rejected_with_400(
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    staff = staff_client(uuid.uuid4())
    trip_id = uuid.uuid4()
    service_day = date(2026, 12, 7)
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=uuid.uuid4(),
            line_code="L1",
            service_date=service_day,
            public_identifier="L1-0900",
        ),
        clock=_FixedClock(datetime(2026, 12, 7, 11, 0, tzinfo=UTC)),
    )

    for bad_payload in [
        {"capacity": 0},
        {"capacity": -5},
        {"capacity": 1001},
        {"capacity": 2147483648},
        {"capacity": "5"},
        {"capacity": 5.0},
        {"capacity": "not-an-int"},
        {"capacity": True},
        {"capacity": False},
        {},
    ]:
        res_veh = staff.put("/api/occupancy/v1/staff/vehicle-types/MINI", bad_payload, format="json")
        assert res_veh.status_code == 400
        assert res_veh.json()["error"]["code"] == "VALIDATION_ERROR"

        res_trip = staff.put(
            f"/api/occupancy/v1/staff/trips/{trip_id}/capacity?serviceDate={service_day.isoformat()}",
            bad_payload,
            format="json",
        )
        assert res_trip.status_code == 400
        assert res_trip.json()["error"]["code"] == "VALIDATION_ERROR"

    # Missing or malformed serviceDate query parameter returns 400 VALIDATION_ERROR.
    for bad_url in [
        f"/api/occupancy/v1/staff/trips/{trip_id}/capacity",
        f"/api/occupancy/v1/staff/trips/{trip_id}/capacity?serviceDate=not-a-date",
    ]:
        res_date = staff.put(bad_url, {"capacity": 40}, format="json")
        assert res_date.status_code == 400
        assert res_date.json()["error"]["code"] == "VALIDATION_ERROR"

    # Over-length (65 chars) or malformed vehicle type codes return 400, never 500.
    for bad_code in ["A" * 65, "invalid space", "bad$char"]:
        res_code = staff.put(f"/api/occupancy/v1/staff/vehicle-types/{bad_code}", {"capacity": 40}, format="json")
        assert res_code.status_code == 400
        assert res_code.json()["error"]["code"] == "VALIDATION_ERROR"

    assert VehicleTypeCapacity.objects.count() == 0
    assert TripCapacity.objects.count() == 0


@pytest.mark.req("FR-054")
def test_trip_override_for_unknown_projection_returns_404_without_creating_rows(
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    staff = staff_client(uuid.uuid4())
    unknown_trip_id = uuid.uuid4()
    service_day = date(2026, 12, 7)

    res = staff.put(
        f"/api/occupancy/v1/staff/trips/{unknown_trip_id}/capacity?serviceDate={service_day.isoformat()}",
        {"capacity": 55},
        format="json",
    )
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "TRIP_OCCUPANCY_NOT_FOUND"

    with pytest.raises(TripOccupancyNotFound):
        services.set_trip_capacity_override(
            unknown_trip_id,
            service_day,
            capacity=55,
            actor_id=uuid.uuid4(),
        )

    assert TripCapacity.objects.filter(trip_id=unknown_trip_id).count() == 0
    assert OccupancyEstimate.objects.filter(trip_id=unknown_trip_id).count() == 0
    assert StaffAuditLog.objects.count() == 0


@pytest.mark.req("FR-054")
def test_service_rejects_out_of_range_capacity_and_invalid_vehicle_type() -> None:
    service_day = date(2026, 12, 7)
    for invalid_cap in (0, -1, 1001, 2147483648, True):
        with pytest.raises(InvalidCapacityError):
            services.set_trip_capacity_override(
                uuid.uuid4(),
                service_day,
                capacity=invalid_cap,
                actor_id=uuid.uuid4(),
            )

    for invalid_code in ("   ", "X" * 65, "bad code!"):
        with pytest.raises(InvalidCapacityError):
            services.set_vehicle_type_capacity(invalid_code, capacity=40, actor_id=uuid.uuid4())


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-054")
@pytest.mark.req("NFR-057")
def test_concurrent_first_creates_and_override_vs_vehicle_type_races_on_postgresql() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row-level locking concurrency test")

    now = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
    actor_id = uuid.uuid4()

    # 1. Two concurrent first-creates on VehicleTypeCapacity must produce version 1 and version 2
    #    with one audit row having previousCapacity=None and the second having the winner's capacity.
    b1 = threading.Barrier(2)

    def _create_veh(cap: int) -> None:
        try:
            b1.wait(timeout=5)
            services.set_vehicle_type_capacity("DOUBLE_DECKER", capacity=cap, actor_id=actor_id, clock=_FixedClock(now))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        for fut in [pool.submit(_create_veh, 80), pool.submit(_create_veh, 90)]:
            fut.result()

    veh = VehicleTypeCapacity.objects.get(vehicle_type_code="DOUBLE_DECKER")
    assert veh.version == 2
    veh_audits = list(
        StaffAuditLog.objects.filter(entity_type="VEHICLE_TYPE", entity_id="DOUBLE_DECKER").order_by("created_at")
    )
    assert {a.changes["version"] for a in veh_audits} == {1, 2}
    prev_caps = [a.changes["previousCapacity"] for a in veh_audits]
    assert None in prev_caps
    assert any(p in {80, 90} for p in prev_caps)

    # 2. Race set_vehicle_type_capacity(95) against set_trip_capacity_override(72):
    #    override 72 TRIP_OVERRIDE must always win in both TripCapacity and OccupancyEstimate.
    trip_id = uuid.uuid4()
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=uuid.uuid4(),
            line_code="L9",
            service_date=date(2026, 12, 7),
            public_identifier="L9-RACE",
            vehicle_type_code="DOUBLE_DECKER",
        ),
        clock=_FixedClock(now),
    )

    b2 = threading.Barrier(2)

    def _run_veh_refresh() -> None:
        try:
            b2.wait(timeout=5)
            services.set_vehicle_type_capacity("DOUBLE_DECKER", capacity=95, actor_id=actor_id, clock=_FixedClock(now))
        finally:
            connections.close_all()

    def _run_trip_override() -> None:
        try:
            b2.wait(timeout=5)
            services.set_trip_capacity_override(
                trip_id,
                date(2026, 12, 7),
                capacity=72,
                actor_id=actor_id,
                clock=_FixedClock(now),
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_veh = pool.submit(_run_veh_refresh)
        f_ovr = pool.submit(_run_trip_override)
        f_veh.result()
        f_ovr.result()

    est = OccupancyEstimate.objects.get(trip_id=trip_id, service_date=date(2026, 12, 7))
    assert est.capacity == 72
    assert est.capacity_source == TripCapacity.Source.TRIP_OVERRIDE
