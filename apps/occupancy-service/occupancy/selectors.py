"""Read queries for trip capacity and occupancy estimates (FR-050, FR-056, NFR-024)."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from django.db.models import Exists, OuterRef, QuerySet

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


def summarize_attribution_uncertainty(
    trip_keys: list[tuple[uuid.UUID, date]],
) -> dict[tuple[uuid.UUID, date], AttributionUncertaintySummary]:
    """Batch-load direct vs shared-stop split attribution counts and allocation modes per trip/date (FR-056)."""
    if not trip_keys:
        return {}
    trip_ids = {tid for tid, _ in trip_keys}
    service_dates = {svc_date for _, svc_date in trip_keys}
    rows = BoardingAttribution.objects.filter(
        trip_id__in=trip_ids,
        service_date__in=service_dates,
    ).values_list(
        "trip_id",
        "service_date",
        "weight",
        "observation__allocation_mode",
    )
    key_set = set(trip_keys)
    modes_by_trip: dict[tuple[uuid.UUID, date], set[str]] = {}
    direct_by_trip: dict[tuple[uuid.UUID, date], int] = {}
    split_by_trip: dict[tuple[uuid.UUID, date], int] = {}
    split_modes_by_trip: dict[tuple[uuid.UUID, date], set[str]] = {}

    for tid, svc_date, weight, mode in rows:
        key = (tid, svc_date)
        if key not in key_set:
            continue
        modes_by_trip.setdefault(key, set()).add(str(mode))
        if weight >= Decimal("1.000000"):
            direct_by_trip[key] = direct_by_trip.get(key, 0) + 1
        else:
            split_by_trip[key] = split_by_trip.get(key, 0) + 1
            split_modes_by_trip.setdefault(key, set()).add(str(mode))

    summaries: dict[tuple[uuid.UUID, date], AttributionUncertaintySummary] = {}
    for key in trip_keys:
        direct = direct_by_trip.get(key, 0)
        split = split_by_trip.get(key, 0)
        modes = tuple(sorted(modes_by_trip.get(key, set())))
        if direct == 0 and split == 0:
            confidence = "NONE"
        elif split == 0:
            confidence = "SINGLE_CANDIDATE"
        elif BoardingObservation.AllocationMode.EQUAL_SHARE in split_modes_by_trip.get(key, set()):
            confidence = "COLD_START_EQUAL_SHARE_SPLIT"
        else:
            confidence = "HISTORICAL_DEMAND_SPLIT"
        summaries[key] = AttributionUncertaintySummary(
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
    """Attach projection metadata, live completeness, and attribution uncertainty to OccupancyEstimate rows."""
    now = clock.now()
    trip_keys = [(est.trip_id, est.service_date) for est in estimates]
    trip_ids = {tid for tid, _ in trip_keys}
    service_dates = {svc_date for _, svc_date in trip_keys}
    projections = {
        (proj.trip_id, proj.service_date): proj
        for proj in TripScheduleProjection.objects.filter(trip_id__in=trip_ids, service_date__in=service_dates)
    }
    uncertainties = summarize_attribution_uncertainty(trip_keys)
    default_uncertainty = AttributionUncertaintySummary()
    return [
        _to_snapshot(
            est,
            projections.get((est.trip_id, est.service_date)),
            uncertainties.get((est.trip_id, est.service_date), default_uncertainty),
            now=now,
        )
        for est in estimates
    ]


def get_trip_occupancy_snapshot(
    trip_id: uuid.UUID,
    *,
    service_date: date,
    clock: Clock = default_clock,
) -> TripOccupancySnapshot | None:
    """Return a single trip occupancy snapshot with live staleness check and uncertainty (FR-050, FR-056)."""
    estimate = OccupancyEstimate.objects.filter(trip_id=trip_id, service_date=service_date).first()
    if estimate is None:
        return None
    projection = TripScheduleProjection.objects.filter(trip_id=trip_id, service_date=service_date).first()
    uncertainty = summarize_attribution_uncertainty([(trip_id, service_date)]).get(
        (trip_id, service_date),
        AttributionUncertaintySummary(),
    )
    return _to_snapshot(estimate, projection, uncertainty, now=clock.now())


def list_vehicle_type_capacities() -> QuerySet[VehicleTypeCapacity]:
    """Return configured vehicle-type capacities ordered by code (FR-054)."""
    return VehicleTypeCapacity.objects.all().order_by("vehicle_type_code", "id")


def stop_boarding_counts(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    stop_id: uuid.UUID | None = None,
) -> list[dict[str, object]]:
    """Aggregate accepted entrance boardings (total, attributed, unattributed) per stop in SQL (FR-052)."""
    from django.db.models import Count, Q

    qs = BoardingObservation.objects.all()
    if start is not None:
        qs = qs.filter(validated_at__gte=start)
    if end is not None:
        qs = qs.filter(validated_at__lte=end)
    if stop_id is not None:
        qs = qs.filter(stop_id=stop_id)
    rows = (
        qs.values("stop_id")
        .annotate(
            boardings=Count("id"),
            attributed_count=Count("id", filter=Q(attributed=True)),
            unattributed_count=Count("id", filter=Q(attributed=False)),
        )
        .order_by("-boardings", "stop_id")
    )
    return [
        {
            "stopId": str(row["stop_id"]),
            "boardings": int(row["boardings"]),
            "attributedBoardings": int(row["attributed_count"]),
            "unattributedBoardings": int(row["unattributed_count"]),
        }
        for row in rows
    ]


def busiest_trips_usage(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    line_id: uuid.UUID | None = None,
    limit: int = 50,
    clock: Clock = default_clock,
) -> dict[str, object]:
    """Return trips (including zero-boarding scheduled trips) ranked by attributed boardings, plus dataset totals."""
    from zoneinfo import ZoneInfo

    from django.conf import settings
    from django.db.models import Count, Q, Sum

    from occupancy.services import compute_estimated_available_capacity, resolve_effective_capacity

    obs_qs = BoardingObservation.objects.all()
    attr_qs = BoardingAttribution.objects.all()
    if start is not None:
        obs_qs = obs_qs.filter(validated_at__gte=start)
        attr_qs = attr_qs.filter(observation__validated_at__gte=start)
    if end is not None:
        obs_qs = obs_qs.filter(validated_at__lte=end)
        attr_qs = attr_qs.filter(observation__validated_at__lte=end)
    if line_id is not None:
        attr_qs = attr_qs.filter(line_id=line_id)

    obs_totals = obs_qs.aggregate(
        total_count=Count("id"),
        attributed_count=Count("id", filter=Q(attributed=True)),
        unattributed_count=Count("id", filter=Q(attributed=False)),
    )

    aggregated = list(
        attr_qs.values("trip_id", "service_date")
        .annotate(boardings=Sum("attributed_boardings"))
        .order_by("-boardings", "trip_id", "service_date")[:limit]
    )
    ranked_boardings: list[tuple[uuid.UUID, date, Decimal | None]] = [
        (row["trip_id"], row["service_date"], Decimal(str(row["boardings"])))
        for row in aggregated
        if row["boardings"] is not None
    ]
    seen_trip_keys = {(tid, svc_date) for tid, svc_date, _ in ranked_boardings}

    # Include scheduled/estimated trips that have no attributed boardings in the requested scope (Criterion 3).
    if len(ranked_boardings) < limit:
        tz = ZoneInfo(str(getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon")))
        proj_qs = TripScheduleProjection.objects.all()
        if line_id is not None:
            proj_qs = proj_qs.filter(line_id=line_id)
        if start is not None:
            proj_qs = proj_qs.filter(service_date__gte=start.astimezone(tz).date())
        if end is not None:
            proj_qs = proj_qs.filter(service_date__lte=end.astimezone(tz).date())
        for unboarded_tid, unboarded_date in proj_qs.order_by("-service_date", "trip_id").values_list(
            "trip_id", "service_date"
        ):
            key = (unboarded_tid, unboarded_date)
            if key in seen_trip_keys:
                continue
            ranked_boardings.append((unboarded_tid, unboarded_date, None))
            seen_trip_keys.add(key)
            if len(ranked_boardings) >= limit:
                break

    all_trip_ids = {tid for tid, _, _ in ranked_boardings}
    all_service_dates = {svc_date for _, svc_date, _ in ranked_boardings}
    estimates = {
        (est.trip_id, est.service_date): est
        for est in OccupancyEstimate.objects.filter(trip_id__in=all_trip_ids, service_date__in=all_service_dates)
    }
    projections = {
        (proj.trip_id, proj.service_date): proj
        for proj in TripScheduleProjection.objects.filter(trip_id__in=all_trip_ids, service_date__in=all_service_dates)
    }
    now = clock.now()
    basis = "PERIOD" if (start is not None or end is not None) else "ALL_TIME"

    items: list[dict[str, object]] = []
    for tid, svc_date, raw_boardings in ranked_boardings:
        key = (tid, svc_date)
        est = estimates.get(key)
        proj = projections.get(key)
        if est is not None and est.capacity is not None:
            capacity: int | None = est.capacity
        else:
            capacity, _ = resolve_effective_capacity(
                tid,
                svc_date,
                proj.vehicle_type_code if proj is not None else None,
            )

        quantized = raw_boardings.quantize(Decimal("0.0001")) if raw_boardings is not None else None
        # Compute available capacity on the exact same basis (PERIOD vs ALL_TIME) as estimatedBoardings.
        available = compute_estimated_available_capacity(capacity, quantized)
        completeness = resolve_completeness(
            capacity=capacity,
            has_boarding_data=quantized is not None,
            last_synced_at=proj.last_synced_at if proj is not None else None,
            now=now,
            service_date=proj.service_date if proj is not None else svc_date,
            is_stale=proj.is_stale if proj is not None else False,
        )
        items.append(
            {
                "tripId": str(tid),
                "lineId": str(proj.line_id) if proj is not None else None,
                "lineCode": proj.line_code if proj is not None else "",
                "serviceDate": (proj.service_date if proj is not None else svc_date).isoformat(),
                "publicIdentifier": proj.public_identifier if proj is not None else "",
                "capacity": capacity,
                "estimatedBoardings": float(quantized) if quantized is not None else None,
                "estimatedAvailableCapacity": available,
                "basis": basis,
                "completeness": completeness,
            }
        )

    return {
        "basis": basis,
        "totalEntranceBoardings": int(obs_totals["total_count"] or 0),
        "attributedBoardings": int(obs_totals["attributed_count"] or 0),
        "unattributedBoardings": int(obs_totals["unattributed_count"] or 0),
        "items": items,
    }


def peak_hours_usage(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    stop_id: uuid.UUID | None = None,
) -> tuple[str, list[dict[str, object]]]:
    """Group entrance boardings in SQL by OPERATING_TIMEZONE (Europe/Lisbon) local hour descending (FR-052, NFR-033)."""
    from zoneinfo import ZoneInfo

    from django.conf import settings
    from django.db.models import Count
    from django.db.models.functions import ExtractHour

    tz_name = str(getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon"))
    tz = ZoneInfo(tz_name)
    qs = BoardingObservation.objects.all()
    if start is not None:
        qs = qs.filter(validated_at__gte=start)
    if end is not None:
        qs = qs.filter(validated_at__lte=end)
    if stop_id is not None:
        qs = qs.filter(stop_id=stop_id)

    rows = (
        qs.annotate(local_hour=ExtractHour("validated_at", tzinfo=tz))
        .values("local_hour")
        .annotate(boardings=Count("id"))
        .order_by("-boardings", "local_hour")
    )
    return (
        tz_name,
        [{"hour": int(row["local_hour"]), "boardings": int(row["boardings"])} for row in rows],
    )


def stop_hourly_boarding_counts(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    stop_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """Aggregate entrance boardings in SQL by stop and OPERATING_TIMEZONE local hour (FR-083, NFR-033)."""
    from zoneinfo import ZoneInfo

    from django.conf import settings
    from django.db.models import Count, Q
    from django.db.models.functions import ExtractHour

    from common.clock import to_iso

    tz_name = str(getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon"))
    tz = ZoneInfo(tz_name)
    qs = BoardingObservation.objects.all()
    if start is not None:
        qs = qs.filter(validated_at__gte=start)
    if end is not None:
        qs = qs.filter(validated_at__lte=end)
    if stop_id is not None:
        qs = qs.filter(stop_id=stop_id)

    rows = list(
        qs.annotate(local_hour=ExtractHour("validated_at", tzinfo=tz))
        .values("stop_id", "local_hour")
        .annotate(
            boardings=Count("id"),
            attributed_count=Count("id", filter=Q(attributed=True)),
            unattributed_count=Count("id", filter=Q(attributed=False)),
        )
        .order_by("-boardings", "stop_id", "local_hour")
    )
    items = [
        {
            "stopId": str(row["stop_id"]),
            "hour": int(row["local_hour"]),
            "boardings": int(row["boardings"]),
            "attributedBoardings": int(row["attributed_count"]),
            "unattributedBoardings": int(row["unattributed_count"]),
        }
        for row in rows
    ]
    basis = "PERIOD" if (start is not None or end is not None) else "ALL_TIME"
    return {
        "operatingTimezone": tz_name,
        "grouping": ["stopId", "hour"],
        "period": {
            "basis": basis,
            "from": to_iso(start) if start is not None else None,
            "to": to_iso(end) if end is not None else None,
        },
        "totals": {
            "totalBoardings": sum(int(row["boardings"]) for row in rows),
            "attributedBoardings": sum(int(row["attributed_count"]) for row in rows),
            "unattributedBoardings": sum(int(row["unattributed_count"]) for row in rows),
        },
        "items": items,
    }
