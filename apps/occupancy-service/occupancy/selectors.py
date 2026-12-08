"""Read queries for trip capacity and occupancy estimates (FR-050, FR-056, NFR-024)."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from django.db.models import Exists, OuterRef, QuerySet

from common.clock import Clock, default_clock
from occupancy.models import OccupancyEstimate, TripScheduleProjection, VehicleTypeCapacity
from occupancy.services import resolve_completeness


@dataclass(frozen=True)
class TripOccupancySnapshot:
    """Read DTO pairing stored capacity with live-evaluated estimate completeness (FR-050, A-03 §2.4)."""

    id: uuid.UUID
    trip_id: uuid.UUID
    line_id: uuid.UUID | None
    line_code: str
    service_date: date | None
    public_identifier: str
    vehicle_type_code: str | None
    operational_status: str | None
    capacity: int | None
    capacity_source: str | None
    estimated_boardings: Decimal | None
    estimated_available_capacity: int | None
    completeness: str
    is_estimated: bool
    alighting_tracked: bool
    as_of: datetime
    rule_version: str
    version: int


def _to_snapshot(
    estimate: OccupancyEstimate,
    projection: TripScheduleProjection | None,
    *,
    now: datetime,
) -> TripOccupancySnapshot:
    last_synced_at = projection.last_synced_at if projection is not None else None
    service_date = projection.service_date if projection is not None else estimate.service_date
    is_stale = projection.is_stale if projection is not None else False
    completeness = resolve_completeness(
        capacity=estimate.capacity,
        has_boarding_data=estimate.estimated_boardings is not None,
        last_synced_at=last_synced_at,
        now=now,
        service_date=service_date,
        is_stale=is_stale,
    )
    return TripOccupancySnapshot(
        id=estimate.id,
        trip_id=estimate.trip_id,
        line_id=projection.line_id if projection is not None else None,
        line_code=projection.line_code if projection is not None else "",
        service_date=service_date,
        public_identifier=projection.public_identifier if projection is not None else "",
        vehicle_type_code=projection.vehicle_type_code if projection is not None else None,
        operational_status=projection.operational_status if projection is not None else None,
        capacity=estimate.capacity,
        capacity_source=estimate.capacity_source,
        estimated_boardings=estimate.estimated_boardings,
        estimated_available_capacity=estimate.estimated_available_capacity,
        completeness=completeness,
        is_estimated=estimate.is_estimated,
        alighting_tracked=estimate.alighting_tracked,
        as_of=estimate.as_of,
        rule_version=estimate.rule_version,
        version=estimate.version,
    )


def estimate_queryset(
    *,
    service_date: date | None = None,
    line_id: uuid.UUID | None = None,
) -> QuerySet[OccupancyEstimate]:
    """Return ordered OccupancyEstimate queryset optionally filtered by projection metadata."""
    qs = OccupancyEstimate.objects.all()
    if service_date is not None:
        qs = qs.filter(service_date=service_date)
    if line_id is not None:
        qs = qs.filter(
            Exists(
                TripScheduleProjection.objects.filter(
                    trip_id=OuterRef("trip_id"),
                    service_date=OuterRef("service_date"),
                    line_id=line_id,
                )
            )
        )
    return qs.order_by("-as_of", "trip_id", "service_date")


def serialize_estimates(
    estimates: list[OccupancyEstimate],
    *,
    clock: Clock = default_clock,
) -> list[TripOccupancySnapshot]:
    """Attach projection metadata and live completeness to a page of OccupancyEstimate rows."""
    now = clock.now()
    trip_ids = {est.trip_id for est in estimates}
    service_dates = {est.service_date for est in estimates}
    projections = {
        (proj.trip_id, proj.service_date): proj
        for proj in TripScheduleProjection.objects.filter(trip_id__in=trip_ids, service_date__in=service_dates)
    }
    return [_to_snapshot(est, projections.get((est.trip_id, est.service_date)), now=now) for est in estimates]


def get_trip_occupancy_snapshot(
    trip_id: uuid.UUID,
    *,
    service_date: date,
    clock: Clock = default_clock,
) -> TripOccupancySnapshot | None:
    """Return a single trip occupancy snapshot with live staleness check (FR-050)."""
    estimate = OccupancyEstimate.objects.filter(trip_id=trip_id, service_date=service_date).first()
    if estimate is None:
        return None
    projection = TripScheduleProjection.objects.filter(trip_id=trip_id, service_date=service_date).first()
    return _to_snapshot(estimate, projection, now=clock.now())


def list_vehicle_type_capacities() -> QuerySet[VehicleTypeCapacity]:
    """Return configured vehicle-type capacities ordered by code (FR-054)."""
    return VehicleTypeCapacity.objects.all().order_by("vehicle_type_code", "id")
