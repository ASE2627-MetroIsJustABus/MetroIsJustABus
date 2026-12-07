"""Read queries for trip capacity and occupancy estimates (FR-050, FR-056, NFR-024)."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from django.db.models import QuerySet

from common.clock import Clock, default_clock
from occupancy.models import (
    BoardingAttribution,
    BoardingObservation,
    OccupancyEstimate,
    TripScheduleProjection,
    VehicleTypeCapacity,
)
from occupancy.services import resolve_completeness


@dataclass(frozen=True)
class AttributionUncertaintySummary:
    """Quantifies whether a trip's estimated boardings came from direct or shared-stop split attributions (FR-056)."""

    allocation_modes: tuple[str, ...] = ()
    direct_attribution_count: int = 0
    split_attribution_count: int = 0
    attribution_confidence: str = "NONE"


@dataclass(frozen=True)
class TripOccupancySnapshot:
    """Read DTO pairing stored capacity with live-evaluated estimate completeness and attribution uncertainty."""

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
    allocation_modes: tuple[str, ...]
    direct_attribution_count: int
    split_attribution_count: int
    attribution_confidence: str
    as_of: datetime
    rule_version: str
    version: int


def summarize_attribution_uncertainty(trip_ids: list[uuid.UUID]) -> dict[uuid.UUID, AttributionUncertaintySummary]:
    """Batch-load direct vs shared-stop split attribution counts and allocation modes per trip (FR-056)."""
    if not trip_ids:
        return {}
    rows = BoardingAttribution.objects.filter(trip_id__in=trip_ids).values_list(
        "trip_id",
        "weight",
        "observation__allocation_mode",
    )
    modes_by_trip: dict[uuid.UUID, set[str]] = {}
    direct_by_trip: dict[uuid.UUID, int] = {}
    split_by_trip: dict[uuid.UUID, int] = {}
    split_modes_by_trip: dict[uuid.UUID, set[str]] = {}

    for tid, weight, mode in rows:
        modes_by_trip.setdefault(tid, set()).add(str(mode))
        if weight >= Decimal("1.000000"):
            direct_by_trip[tid] = direct_by_trip.get(tid, 0) + 1
        else:
            split_by_trip[tid] = split_by_trip.get(tid, 0) + 1
            split_modes_by_trip.setdefault(tid, set()).add(str(mode))

    summaries: dict[uuid.UUID, AttributionUncertaintySummary] = {}
    for tid in trip_ids:
        direct = direct_by_trip.get(tid, 0)
        split = split_by_trip.get(tid, 0)
        modes = tuple(sorted(modes_by_trip.get(tid, set())))
        if direct == 0 and split == 0:
            confidence = "NONE"
        elif split == 0:
            confidence = "SINGLE_CANDIDATE"
        elif BoardingObservation.AllocationMode.EQUAL_SHARE in split_modes_by_trip.get(tid, set()):
            confidence = "COLD_START_EQUAL_SHARE_SPLIT"
        else:
            confidence = "HISTORICAL_DEMAND_SPLIT"
        summaries[tid] = AttributionUncertaintySummary(
            allocation_modes=modes,
            direct_attribution_count=direct,
            split_attribution_count=split,
            attribution_confidence=confidence,
        )
    return summaries


def _to_snapshot(
    estimate: OccupancyEstimate,
    projection: TripScheduleProjection | None,
    uncertainty: AttributionUncertaintySummary,
    *,
    now: datetime,
) -> TripOccupancySnapshot:
    last_synced_at = projection.last_synced_at if projection is not None else None
    service_date = projection.service_date if projection is not None else None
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
        allocation_modes=uncertainty.allocation_modes,
        direct_attribution_count=uncertainty.direct_attribution_count,
        split_attribution_count=uncertainty.split_attribution_count,
        attribution_confidence=uncertainty.attribution_confidence,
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
    if service_date is not None or line_id is not None:
        proj_qs = TripScheduleProjection.objects.all()
        if service_date is not None:
            proj_qs = proj_qs.filter(service_date=service_date)
        if line_id is not None:
            proj_qs = proj_qs.filter(line_id=line_id)
        qs = qs.filter(trip_id__in=proj_qs.values_list("trip_id", flat=True))
    return qs.order_by("-as_of", "trip_id")


def serialize_estimates(
    estimates: list[OccupancyEstimate],
    *,
    clock: Clock = default_clock,
) -> list[TripOccupancySnapshot]:
    """Attach projection metadata, live completeness, and attribution uncertainty to OccupancyEstimate rows."""
    now = clock.now()
    trip_ids = [est.trip_id for est in estimates]
    projections = {proj.trip_id: proj for proj in TripScheduleProjection.objects.filter(trip_id__in=trip_ids)}
    uncertainties = summarize_attribution_uncertainty(trip_ids)
    default_uncertainty = AttributionUncertaintySummary()
    return [
        _to_snapshot(
            est,
            projections.get(est.trip_id),
            uncertainties.get(est.trip_id, default_uncertainty),
            now=now,
        )
        for est in estimates
    ]


def get_trip_occupancy_snapshot(
    trip_id: uuid.UUID,
    *,
    clock: Clock = default_clock,
) -> TripOccupancySnapshot | None:
    """Return a single trip occupancy snapshot with live staleness check and attribution uncertainty (FR-050, FR-056)."""
    estimate = OccupancyEstimate.objects.filter(trip_id=trip_id).first()
    if estimate is None:
        return None
    projection = TripScheduleProjection.objects.filter(trip_id=trip_id).first()
    uncertainty = summarize_attribution_uncertainty([trip_id]).get(trip_id, AttributionUncertaintySummary())
    return _to_snapshot(estimate, projection, uncertainty, now=clock.now())


def list_vehicle_type_capacities() -> QuerySet[VehicleTypeCapacity]:
    """Return configured vehicle-type capacities ordered by code (FR-054)."""
    return VehicleTypeCapacity.objects.all().order_by("vehicle_type_code", "id")
