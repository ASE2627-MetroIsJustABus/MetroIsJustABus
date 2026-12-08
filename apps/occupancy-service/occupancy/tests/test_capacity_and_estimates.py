import json
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO

import httpx
import jwt
import pytest
from django.core.management import call_command
from django.db import connection, connections
from rest_framework.test import APIClient

from common.http import ServiceHttpClient
from occupancy import selectors, services
from occupancy.clients import CoreScheduleClient
from occupancy.models import (
    BoardingAttribution,
    BoardingObservation,
    OccupancyEstimate,
    OperationalStatus,
    TripCapacity,
    TripScheduleProjection,
    TripStopProjection,
    VehicleTypeCapacity,
)

pytestmark = [pytest.mark.django_db]


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


@pytest.mark.unit
@pytest.mark.req("FR-050")
def test_compute_estimated_available_capacity_distinguishes_total_and_available() -> None:
    assert services.compute_estimated_available_capacity(None, Decimal("12.0")) is None
    assert services.compute_estimated_available_capacity(50, None) is None
    assert services.compute_estimated_available_capacity(50, Decimal("12.4")) == 38
    assert services.compute_estimated_available_capacity(50, Decimal("12.6")) == 37
    # Never reports negative available capacity or legal over-capacity violation (A-03 §2.4).
    assert services.compute_estimated_available_capacity(20, Decimal("25.0")) == 0


@pytest.mark.unit
@pytest.mark.req("FR-050")
@pytest.mark.req("NFR-024")
def test_resolve_completeness_handles_no_boardings_unknown_capacity_stale_and_historical() -> None:
    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    assert (
        services.resolve_completeness(
            capacity=None,
            has_boarding_data=False,
            last_synced_at=now,
            now=now,
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.UNKNOWN_CAPACITY
    )
    assert (
        services.resolve_completeness(
            capacity=50,
            has_boarding_data=False,
            last_synced_at=now,
            now=now,
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.NO_BOARDING_DATA
    )
    assert (
        services.resolve_completeness(
            capacity=50,
            has_boarding_data=True,
            last_synced_at=None,
            now=now,
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.STALE
    )
    assert (
        services.resolve_completeness(
            capacity=50,
            has_boarding_data=True,
            last_synced_at=now,
            now=now,
            is_stale=True,
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.STALE
    )
    assert (
        services.resolve_completeness(
            capacity=50,
            has_boarding_data=True,
            last_synced_at=now - timedelta(minutes=31),
            now=now,
            service_date=date(2026, 12, 7),
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.STALE
    )
    # Finalized historical trip synced after its service day ended does not turn STALE later.
    assert (
        services.resolve_completeness(
            capacity=50,
            has_boarding_data=True,
            last_synced_at=datetime(2026, 12, 6, 1, 0, tzinfo=UTC),
            now=now,
            service_date=date(2026, 12, 5),
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.COMPLETE
    )
    assert (
        services.resolve_completeness(
            capacity=50,
            has_boarding_data=True,
            last_synced_at=now - timedelta(minutes=10),
            now=now,
            service_date=date(2026, 12, 7),
            stale_after_minutes=30,
        )
        == OccupancyEstimate.Completeness.COMPLETE
    )


@pytest.mark.req("FR-050")
def test_trip_capacity_association_and_estimate_calculation_under_a03_weights() -> None:
    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    clock = _FixedClock(now)
    trip_id = uuid.uuid4()
    line_id = uuid.uuid4()

    service_day = date(2026, 12, 7)
    VehicleTypeCapacity.objects.create(vehicle_type_code="STD_BUS", capacity=60)
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=line_id,
            line_code="L1",
            service_date=service_day,
            public_identifier="L1-0900",
            vehicle_type_code="STD_BUS",
            operational_status=OperationalStatus.ON_TIME,
        ),
        clock=clock,
    )

    # Before any boarding data arrives, estimate reports NO_BOARDING_DATA with null estimates (Principle 9).
    initial_est = OccupancyEstimate.objects.get(trip_id=trip_id, service_date=service_day)
    assert initial_est.capacity == 60
    assert initial_est.estimated_boardings is None
    assert initial_est.estimated_available_capacity is None
    assert initial_est.completeness == OccupancyEstimate.Completeness.NO_BOARDING_DATA

    # Record 2.5 attributed boardings across three A-03 observations (each 0 < weight <= 1, attributed == weight).
    for offset_min, share in ((15, Decimal("1.000000")), (10, Decimal("1.000000")), (5, Decimal("0.500000"))):
        obs = BoardingObservation.objects.create(
            event_id=uuid.uuid4(),
            stop_id=uuid.uuid4(),
            validated_at=now - timedelta(minutes=offset_min),
            received_at=now - timedelta(minutes=offset_min),
            attributed=True,
            allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
        )
        BoardingAttribution.objects.create(
            observation=obs,
            trip_id=trip_id,
            service_date=service_day,
            line_id=line_id,
            weight=share,
            attributed_boardings=share,
        )

    estimate = services.recalculate_trip_occupancy_estimate(trip_id, service_day, clock=clock)

    # Total capacity stays separate from derived available capacity (2.5 rounds half-up to 3 -> 60 - 3 = 57).
    assert estimate.capacity == 60
    assert estimate.capacity_source == TripCapacity.Source.VEHICLE_TYPE
    assert estimate.estimated_boardings == Decimal("2.5000")
    assert estimate.estimated_available_capacity == 57
    assert estimate.completeness == OccupancyEstimate.Completeness.COMPLETE
    assert estimate.is_estimated is True
    assert estimate.alighting_tracked is False

    # Trip override takes precedence over vehicle type default without losing attributed boardings.
    TripCapacity.objects.create(
        trip_id=trip_id,
        service_date=service_day,
        capacity=80,
        source=TripCapacity.Source.TRIP_OVERRIDE,
        vehicle_type_code="STD_BUS",
    )
    updated = services.recalculate_trip_occupancy_estimate(trip_id, service_day, clock=clock)
    assert updated.capacity == 80
    assert updated.capacity_source == TripCapacity.Source.TRIP_OVERRIDE
    assert updated.estimated_boardings == Decimal("2.5000")
    assert updated.estimated_available_capacity == 77


@pytest.mark.req("FR-050")
def test_staff_api_returns_complete_no_boardings_unknown_and_stale_states_and_issuerless_jwt(
    staff_client: Callable[[uuid.UUID], APIClient],
    passenger_client: Callable[[uuid.UUID], APIClient],
    private_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    trip_complete = uuid.uuid4()
    trip_no_boardings = uuid.uuid4()
    trip_unknown = uuid.uuid4()
    trip_stale = uuid.uuid4()
    line_id = uuid.uuid4()

    TripScheduleProjection.objects.create(
        trip_id=trip_complete,
        line_id=line_id,
        line_code="L1",
        service_date=now.date(),
        public_identifier="T-COMPLETE",
        last_synced_at=now,
    )
    TripCapacity.objects.create(
        trip_id=trip_complete,
        service_date=now.date(),
        capacity=50,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )
    obs = BoardingObservation.objects.create(
        event_id=uuid.uuid4(),
        stop_id=uuid.uuid4(),
        validated_at=now - timedelta(minutes=2),
        received_at=now - timedelta(minutes=2),
        attributed=True,
        allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
    )
    BoardingAttribution.objects.create(
        observation=obs,
        trip_id=trip_complete,
        service_date=now.date(),
        line_id=line_id,
        weight=Decimal("1.000000"),
        attributed_boardings=Decimal("1.000000"),
    )
    services.recalculate_trip_occupancy_estimate(trip_complete, now.date(), clock=_FixedClock(now))

    TripScheduleProjection.objects.create(
        trip_id=trip_no_boardings,
        line_id=line_id,
        line_code="L1",
        service_date=now.date(),
        public_identifier="T-NO-BOARDINGS",
        last_synced_at=now,
    )
    TripCapacity.objects.create(
        trip_id=trip_no_boardings,
        service_date=now.date(),
        capacity=50,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )
    services.recalculate_trip_occupancy_estimate(trip_no_boardings, now.date(), clock=_FixedClock(now))

    TripScheduleProjection.objects.create(
        trip_id=trip_unknown,
        line_id=line_id,
        line_code="L1",
        service_date=now.date(),
        public_identifier="T-UNKNOWN",
        last_synced_at=now,
    )
    services.recalculate_trip_occupancy_estimate(trip_unknown, now.date(), clock=_FixedClock(now))

    TripScheduleProjection.objects.create(
        trip_id=trip_stale,
        line_id=line_id,
        line_code="L1",
        service_date=now.date(),
        public_identifier="T-STALE",
        last_synced_at=now - timedelta(minutes=90),
    )
    TripCapacity.objects.create(
        trip_id=trip_stale,
        service_date=now.date(),
        capacity=45,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )
    services.recalculate_trip_occupancy_estimate(trip_stale, now.date(), clock=_FixedClock(now))

    # Anonymous and passenger access are rejected until A-11 public exposure is settled (FR-101, A-03 §2.4).
    assert APIClient().get("/api/occupancy/v1/staff/trips").status_code == 401
    assert passenger_client(uuid.uuid4()).get("/api/occupancy/v1/staff/trips").status_code == 403

    # Verify default JWT_ISSUER=None accepts valid core-backend staff JWTs that omit `iss`.
    from django.conf import settings

    monkeypatch.setattr(settings, "JWT_ISSUER", None)
    issuerless_token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "role": "staff",
            "exp": int((now + timedelta(hours=1)).timestamp()),
        },
        private_key,
        algorithm="RS256",
    )
    issuerless_staff = APIClient()
    issuerless_staff.credentials(HTTP_AUTHORIZATION=f"Bearer {issuerless_token}")
    assert issuerless_staff.get("/api/occupancy/v1/staff/trips").status_code == 200

    staff = staff_client(uuid.uuid4())
    list_res = staff.get("/api/occupancy/v1/staff/trips")
    assert list_res.status_code == 200
    by_id = {item["tripId"]: item for item in list_res.json()["results"]}

    assert by_id[str(trip_complete)]["capacity"] == 50
    assert by_id[str(trip_complete)]["estimatedBoardings"] == 1.0
    assert by_id[str(trip_complete)]["estimatedAvailableCapacity"] == 49
    assert by_id[str(trip_complete)]["completeness"] == "COMPLETE"
    assert by_id[str(trip_complete)]["isEstimated"] is True
    assert by_id[str(trip_complete)]["alightingTracked"] is False

    assert by_id[str(trip_no_boardings)]["capacity"] == 50
    assert by_id[str(trip_no_boardings)]["estimatedBoardings"] is None
    assert by_id[str(trip_no_boardings)]["estimatedAvailableCapacity"] is None
    assert by_id[str(trip_no_boardings)]["completeness"] == "NO_BOARDING_DATA"

    assert by_id[str(trip_unknown)]["capacity"] is None
    assert by_id[str(trip_unknown)]["estimatedBoardings"] is None
    assert by_id[str(trip_unknown)]["estimatedAvailableCapacity"] is None
    assert by_id[str(trip_unknown)]["completeness"] == "UNKNOWN_CAPACITY"

    assert by_id[str(trip_stale)]["capacity"] == 45
    assert by_id[str(trip_stale)]["completeness"] == "STALE"

    detail_res = staff.get(f"/api/occupancy/v1/staff/trips/{trip_complete}?serviceDate={now.date().isoformat()}")
    assert detail_res.status_code == 200
    assert detail_res.json()["tripId"] == str(trip_complete)

    missing_date_res = staff.get(f"/api/occupancy/v1/staff/trips/{trip_complete}")
    assert missing_date_res.status_code == 400

    missing_res = staff.get(f"/api/occupancy/v1/staff/trips/{uuid.uuid4()}?serviceDate={now.date().isoformat()}")
    assert missing_res.status_code == 404
    assert missing_res.json()["error"]["code"] == "TRIP_OCCUPANCY_NOT_FOUND"

    # Selector helper also reflects live staleness without mutating stored capacity.
    fetched = selectors.get_trip_occupancy_snapshot(
        trip_complete,
        service_date=now.date(),
        clock=_FixedClock(now + timedelta(minutes=90)),
    )
    assert fetched is not None
    assert fetched.completeness == OccupancyEstimate.Completeness.STALE
    assert fetched.capacity == 50


@pytest.mark.req("FR-050")
def test_ingest_core_schedules_and_sync_command_populate_trip_projections_and_estimates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line_id = uuid.uuid4()
    pattern_id = uuid.uuid4()
    trip_id = uuid.uuid4()
    retired_trip_id = uuid.uuid4()
    stop_id = uuid.uuid4()
    service_day = date(2026, 12, 7)
    now = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)

    # Pre-existing projection on the same line/date that is no longer in core's active schedule gets cancelled.
    TripScheduleProjection.objects.create(
        trip_id=retired_trip_id,
        line_id=line_id,
        line_code="L1",
        service_date=service_day,
        public_identifier="L1-OLD",
        operational_status=OperationalStatus.ON_TIME,
        last_synced_at=now - timedelta(minutes=20),
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/core/v1/lines":
            return httpx.Response(
                200,
                json={
                    "next": None,
                    "previous": None,
                    "results": [{"id": str(line_id), "code": "L1", "name": "Line 1"}],
                },
            )
        if request.url.path == f"/api/core/v1/lines/{line_id}/schedule":
            assert request.url.params["serviceDate"] == "2026-12-07"
            return httpx.Response(
                200,
                json={
                    "lineId": str(line_id),
                    "lineCode": "L1",
                    "lineName": "Line 1",
                    "serviceDate": "2026-12-07",
                    "schedule": {"id": str(uuid.uuid4()), "version": 3, "revision": 2},
                    "variant": {"id": str(uuid.uuid4()), "code": "WEEKDAY", "version": 1},
                    "trips": [
                        {
                            "id": str(trip_id),
                            "publicIdentifier": "L1-0830",
                            "patternId": str(pattern_id),
                            "directionLabel": "Outbound",
                            "startTime": "08:30:00",
                            "operationalStatus": "DELAYED",
                            "delayMinutes": 5,
                            "stopTimes": [
                                {
                                    "id": str(uuid.uuid4()),
                                    "position": 1,
                                    "stopId": str(stop_id),
                                    "scheduledDepartureAt": "2026-12-07T08:30:00Z",
                                    "expectedDepartureAt": "2026-12-07T08:35:00Z",
                                }
                            ],
                        }
                    ],
                },
            )
        return httpx.Response(404)

    http_client = ServiceHttpClient(
        base_url="http://core-backend:8000",
        transport=httpx.MockTransport(_handler),
        sleep_fn=lambda _: None,
    )
    core_client = CoreScheduleClient(http_client=http_client)
    synced = services.ingest_core_schedules_for_date(service_day, client=core_client, clock=_FixedClock(now))

    assert [p.trip_id for p in synced] == [trip_id]
    proj = TripScheduleProjection.objects.get(trip_id=trip_id)
    assert proj.line_code == "L1"
    assert proj.operational_status == OperationalStatus.DELAYED
    assert proj.delay_minutes == 5
    assert proj.version == 3
    stop_proj = TripStopProjection.objects.get(trip=proj)
    assert stop_proj.stop_id == stop_id
    assert stop_proj.effective_departure_at == datetime(2026, 12, 7, 8, 35, tzinfo=UTC)

    est = OccupancyEstimate.objects.get(trip_id=trip_id)
    assert est.completeness == OccupancyEstimate.Completeness.UNKNOWN_CAPACITY
    assert est.estimated_boardings is None

    retired_proj = TripScheduleProjection.objects.get(trip_id=retired_trip_id)
    assert retired_proj.operational_status == OperationalStatus.CANCELLED

    # Verify management command --once invokes ingestion cleanly.
    monkeypatch.setattr(
        "occupancy.services.ingest_core_schedules_for_date",
        lambda service_date=None: [proj],
    )
    out = StringIO()
    call_command("sync_trip_projections", "--once", "--service-date", "2026-12-07", stdout=out)
    assert "Synced 1 trip projection(s)." in out.getvalue()
    assert json.loads(json.dumps({"tripId": str(proj.trip_id)}))["tripId"] == str(trip_id)


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-050")
def test_concurrent_recalculations_do_not_lose_boarding_updates_on_postgresql() -> None:
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row-level locking concurrency test")

    now = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    trip_id = uuid.uuid4()
    line_id = uuid.uuid4()
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=line_id,
            line_code="L1",
            service_date=date(2026, 12, 7),
            public_identifier="L1-CONC",
        ),
        clock=_FixedClock(now),
    )
    TripCapacity.objects.create(
        trip_id=trip_id,
        service_date=date(2026, 12, 7),
        capacity=50,
        source=TripCapacity.Source.TRIP_OVERRIDE,
    )

    worker_count = 6
    barrier = threading.Barrier(worker_count)

    def _insert_and_recalculate(idx: int) -> None:
        try:
            barrier.wait(timeout=5)
            with services.transaction.atomic():
                obs = BoardingObservation.objects.create(
                    event_id=uuid.uuid4(),
                    stop_id=uuid.uuid4(),
                    validated_at=now + timedelta(seconds=idx),
                    received_at=now + timedelta(seconds=idx),
                    attributed=True,
                    allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
                )
                BoardingAttribution.objects.create(
                    observation=obs,
                    trip_id=trip_id,
                    service_date=date(2026, 12, 7),
                    line_id=line_id,
                    weight=Decimal("1.000000"),
                    attributed_boardings=Decimal("1.000000"),
                )
                services.recalculate_trip_occupancy_estimate(trip_id, date(2026, 12, 7), clock=_FixedClock(now))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        for fut in [pool.submit(_insert_and_recalculate, i) for i in range(worker_count)]:
            fut.result()

    est = OccupancyEstimate.objects.get(trip_id=trip_id, service_date=date(2026, 12, 7))
    assert est.estimated_boardings == Decimal("6.0000")
    assert est.estimated_available_capacity == 44
    assert est.completeness == OccupancyEstimate.Completeness.COMPLETE


@pytest.mark.req("FR-050")
def test_recurring_trip_id_is_scoped_by_service_date_across_models_and_api(
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    trip_id = uuid.uuid4()
    line_id = uuid.uuid4()
    day_1 = date(2026, 12, 7)
    day_2 = date(2026, 12, 8)
    now_day_2 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)

    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=line_id,
            line_code="L1",
            service_date=day_1,
            public_identifier="L1-0900",
        ),
        clock=_FixedClock(datetime(2026, 12, 7, 23, 55, tzinfo=UTC)),
    )
    services.sync_trip_projection(
        services.TripProjectionInput(
            trip_id=trip_id,
            line_id=line_id,
            line_code="L1",
            service_date=day_2,
            public_identifier="L1-0900",
        ),
        clock=_FixedClock(now_day_2),
    )

    TripCapacity.objects.create(
        trip_id=trip_id, service_date=day_1, capacity=40, source=TripCapacity.Source.TRIP_OVERRIDE
    )
    TripCapacity.objects.create(
        trip_id=trip_id, service_date=day_2, capacity=60, source=TripCapacity.Source.TRIP_OVERRIDE
    )

    obs_1 = BoardingObservation.objects.create(
        event_id=uuid.uuid4(),
        stop_id=uuid.uuid4(),
        validated_at=datetime(2026, 12, 7, 9, 0, tzinfo=UTC),
        received_at=datetime(2026, 12, 7, 9, 0, tzinfo=UTC),
        attributed=True,
        allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
    )
    BoardingAttribution.objects.create(
        observation=obs_1,
        trip_id=trip_id,
        service_date=day_1,
        line_id=line_id,
        weight=Decimal("1.000000"),
        attributed_boardings=Decimal("1.000000"),
    )

    obs_2 = BoardingObservation.objects.create(
        event_id=uuid.uuid4(),
        stop_id=uuid.uuid4(),
        validated_at=now_day_2 - timedelta(minutes=5),
        received_at=now_day_2 - timedelta(minutes=5),
        attributed=True,
        allocation_mode=BoardingObservation.AllocationMode.EQUAL_SHARE,
    )
    BoardingAttribution.objects.create(
        observation=obs_2,
        trip_id=trip_id,
        service_date=day_2,
        line_id=line_id,
        weight=Decimal("0.500000"),
        attributed_boardings=Decimal("0.500000"),
    )

    est_1 = services.recalculate_trip_occupancy_estimate(
        trip_id, day_1, clock=_FixedClock(datetime(2026, 12, 7, 23, 55, tzinfo=UTC))
    )
    est_2 = services.recalculate_trip_occupancy_estimate(trip_id, day_2, clock=_FixedClock(now_day_2))

    assert est_1.capacity == 40
    assert est_1.estimated_boardings == Decimal("1.0000")
    assert est_2.capacity == 60
    assert est_2.estimated_boardings == Decimal("0.5000")

    staff = staff_client(uuid.uuid4())
    assert staff.get(f"/api/occupancy/v1/staff/trips/{trip_id}").status_code == 400
    assert staff.get(f"/api/occupancy/v1/staff/trips/{trip_id}?serviceDate=invalid").status_code == 400

    res_day_1 = staff.get(f"/api/occupancy/v1/staff/trips/{trip_id}?serviceDate={day_1.isoformat()}")
    assert res_day_1.status_code == 200
    assert res_day_1.json()["capacity"] == 40
    assert res_day_1.json()["estimatedBoardings"] == 1.0
    assert res_day_1.json()["serviceDate"] == day_1.isoformat()

    res_day_2 = staff.get(f"/api/occupancy/v1/staff/trips/{trip_id}?serviceDate={day_2.isoformat()}")
    assert res_day_2.status_code == 200
    assert res_day_2.json()["capacity"] == 60
    assert res_day_2.json()["estimatedBoardings"] == 0.5
    assert res_day_2.json()["serviceDate"] == day_2.isoformat()

    res_missing_day = staff.get(f"/api/occupancy/v1/staff/trips/{trip_id}?serviceDate=2026-12-09")
    assert res_missing_day.status_code == 404

    list_day_1 = staff.get(f"/api/occupancy/v1/staff/trips?serviceDate={day_1.isoformat()}")
    assert list_day_1.status_code == 200
    assert len(list_day_1.json()["results"]) == 1
    assert list_day_1.json()["results"][0]["capacity"] == 40
