"""Occupancy domain services: projection ingestion, capacity resolution, and estimate maintenance (FR-050, A-03)."""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum

from common.clock import Clock, default_clock
from occupancy.clients import CoreScheduleClient, CoreTripPayload
from occupancy.exceptions import InvalidCapacityError, TripOccupancyNotFound
from occupancy.models import (
    MAX_VEHICLE_CAPACITY,
    VEHICLE_TYPE_CODE_REGEX,
    BoardingAttribution,
    OccupancyEstimate,
    OperationalStatus,
    StaffAuditLog,
    TripCapacity,
    TripScheduleProjection,
    TripStopProjection,
    VehicleTypeCapacity,
)


@dataclass(frozen=True)
class TripStopProjectionInput:
    stop_id: uuid.UUID
    position: int
    scheduled_departure_at: datetime
    effective_departure_at: datetime


@dataclass(frozen=True)
class TripProjectionInput:
    trip_id: uuid.UUID
    line_id: uuid.UUID
    service_date: date
    line_code: str = ""
    route_pattern_id: uuid.UUID | None = None
    public_identifier: str = ""
    vehicle_type_code: str | None = None
    operational_status: str = OperationalStatus.ON_TIME
    delay_minutes: int | None = None
    version: int = 1
    stops: Sequence[TripStopProjectionInput] = ()


def operating_today(now: datetime) -> date:
    """Return the current local operating service date in OPERATING_TIMEZONE (NFR-033, A-01)."""
    tz = ZoneInfo(str(getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon")))
    return now.astimezone(tz).date()


def compute_estimated_available_capacity(
    capacity: int | None,
    estimated_boardings: Decimal | None,
) -> int | None:
    """Derive available capacity from total capacity and estimated boardings, or None when unknown (A-03 §2.4)."""
    if capacity is None or estimated_boardings is None:
        return None
    rounded_boardings = int(estimated_boardings.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return max(0, capacity - rounded_boardings)


def resolve_completeness(
    *,
    capacity: int | None,
    has_boarding_data: bool = True,
    last_synced_at: datetime | None,
    now: datetime,
    service_date: date | None = None,
    is_stale: bool = False,
    stale_after_minutes: int | None = None,
) -> str:
    """Determine explicit estimate completeness without fabricating missing data (FR-050, A-03 §2.4, NFR-024)."""
    if last_synced_at is None or is_stale:
        return OccupancyEstimate.Completeness.STALE

    threshold_minutes = (
        stale_after_minutes
        if stale_after_minutes is not None
        else int(settings.OCCUPANCY_PROJECTION_STALE_AFTER_MINUTES)
    )
    tz = ZoneInfo(str(getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon")))
    today = now.astimezone(tz).date()
    service_day_end_utc = (
        datetime.combine(service_date + timedelta(days=1), time.min, tzinfo=tz) if service_date is not None else None
    )
    is_finalized_historical = (
        service_date is not None
        and service_date < today
        and service_day_end_utc is not None
        and last_synced_at >= service_day_end_utc
    )
    if not is_finalized_historical and (now - last_synced_at) > timedelta(minutes=threshold_minutes):
        return OccupancyEstimate.Completeness.STALE
    if capacity is None:
        return OccupancyEstimate.Completeness.UNKNOWN_CAPACITY
    if not has_boarding_data:
        return OccupancyEstimate.Completeness.NO_BOARDING_DATA
    return OccupancyEstimate.Completeness.COMPLETE


def resolve_effective_capacity(
    trip_id: uuid.UUID,
    service_date: date,
    vehicle_type_code: str | None = None,
) -> tuple[int | None, str | None]:
    """Resolve stored total capacity using precedence TRIP_OVERRIDE > VEHICLE_TYPE (FR-050, FR-054)."""
    trip_cap = TripCapacity.objects.filter(trip_id=trip_id, service_date=service_date).first()
    if trip_cap is not None:
        return trip_cap.capacity, trip_cap.source
    if vehicle_type_code:
        veh_cap = VehicleTypeCapacity.objects.filter(vehicle_type_code=vehicle_type_code).first()
        if veh_cap is not None:
            return veh_cap.capacity, TripCapacity.Source.VEHICLE_TYPE
    return None, None


def _lock_or_create_estimate(
    trip_id: uuid.UUID,
    service_date: date,
    *,
    now: datetime,
) -> tuple[OccupancyEstimate, bool]:
    """Acquire an exclusive row lock on the trip's OccupancyEstimate row before reading inputs (PostgreSQL safe)."""
    existing = OccupancyEstimate.objects.select_for_update().filter(trip_id=trip_id, service_date=service_date).first()
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            created = OccupancyEstimate.objects.create(
                trip_id=trip_id,
                service_date=service_date,
                capacity=None,
                capacity_source=None,
                estimated_boardings=None,
                estimated_available_capacity=None,
                completeness=OccupancyEstimate.Completeness.STALE,
                is_estimated=True,
                alighting_tracked=False,
                as_of=now,
                rule_version=str(settings.OCCUPANCY_RULE_VERSION),
                version=1,
            )
            return created, True
    except IntegrityError:
        return OccupancyEstimate.objects.select_for_update().get(trip_id=trip_id, service_date=service_date), False


@transaction.atomic
def sync_trip_projection(data: TripProjectionInput, *, clock: Clock = default_clock) -> TripScheduleProjection:
    """Upsert local trip/stop projections from core-backend without overwriting newer schedule versions."""
    now = clock.now()
    existing = (
        TripScheduleProjection.objects.select_for_update()
        .filter(trip_id=data.trip_id, service_date=data.service_date)
        .first()
    )
    if existing is not None and data.version < existing.version:
        return existing

    effective_vehicle_type = (
        data.vehicle_type_code
        if data.vehicle_type_code is not None
        else (existing.vehicle_type_code if existing is not None else None)
    )
    projection, _ = TripScheduleProjection.objects.update_or_create(
        trip_id=data.trip_id,
        service_date=data.service_date,
        defaults={
            "line_id": data.line_id,
            "line_code": data.line_code,
            "route_pattern_id": data.route_pattern_id,
            "public_identifier": data.public_identifier,
            "vehicle_type_code": effective_vehicle_type,
            "operational_status": data.operational_status,
            "delay_minutes": data.delay_minutes,
            "version": data.version,
            "is_stale": False,
            "last_synced_at": now,
        },
    )
    if data.stops:
        TripStopProjection.objects.filter(trip=projection).delete()
        TripStopProjection.objects.bulk_create(
            [
                TripStopProjection(
                    trip=projection,
                    stop_id=stop.stop_id,
                    position=stop.position,
                    scheduled_departure_at=stop.scheduled_departure_at,
                    effective_departure_at=stop.effective_departure_at,
                )
                for stop in data.stops
            ]
        )

    recalculate_trip_occupancy_estimate(data.trip_id, data.service_date, clock=clock)
    return projection


@transaction.atomic
def recalculate_trip_occupancy_estimate(
    trip_id: uuid.UUID,
    service_date: date,
    *,
    clock: Clock = default_clock,
) -> OccupancyEstimate:
    """Lock OccupancyEstimate first, then resolve capacity, freshness, and attributed boardings (FR-050, FR-055)."""
    now = clock.now()
    estimate, just_created = _lock_or_create_estimate(trip_id, service_date, now=now)

    projection = TripScheduleProjection.objects.filter(trip_id=trip_id, service_date=service_date).first()
    vehicle_type_code = projection.vehicle_type_code if projection is not None else None
    last_synced_at = projection.last_synced_at if projection is not None else None
    is_stale = projection.is_stale if projection is not None else False

    today = operating_today(now)
    if (
        not just_created
        and service_date < today
        and estimate.capacity is not None
        and not TripCapacity.objects.filter(
            trip_id=trip_id,
            service_date=service_date,
            source=TripCapacity.Source.TRIP_OVERRIDE,
        ).exists()
    ):
        capacity = estimate.capacity
        capacity_source = estimate.capacity_source
    else:
        capacity, capacity_source = resolve_effective_capacity(trip_id, service_date, vehicle_type_code)

    agg = BoardingAttribution.objects.filter(trip_id=trip_id, service_date=service_date).aggregate(
        total=Sum("attributed_boardings"),
        count=Count("id"),
    )
    has_boarding_data = bool(agg["count"]) and agg["total"] is not None
    estimated_boardings = (
        agg["total"].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if has_boarding_data else None
    )
    available_capacity = compute_estimated_available_capacity(capacity, estimated_boardings)
    completeness = resolve_completeness(
        capacity=capacity,
        has_boarding_data=has_boarding_data,
        last_synced_at=last_synced_at,
        now=now,
        service_date=service_date,
        is_stale=is_stale,
    )

    estimate.capacity = capacity
    estimate.capacity_source = capacity_source
    estimate.estimated_boardings = estimated_boardings
    estimate.estimated_available_capacity = available_capacity
    estimate.completeness = completeness
    estimate.is_estimated = True
    estimate.alighting_tracked = False
    estimate.as_of = now
    estimate.rule_version = str(settings.OCCUPANCY_RULE_VERSION)
    estimate.version = 1 if just_created else (estimate.version + 1)
    estimate.save(
        update_fields=[
            "capacity",
            "capacity_source",
            "estimated_boardings",
            "estimated_available_capacity",
            "completeness",
            "is_estimated",
            "alighting_tracked",
            "as_of",
            "rule_version",
            "version",
            "updated_at",
        ]
    )
    return estimate


def _trip_input_from_core_payload(payload: CoreTripPayload) -> TripProjectionInput:
    return TripProjectionInput(
        trip_id=payload.trip_id,
        line_id=payload.line_id,
        line_code=payload.line_code,
        route_pattern_id=payload.route_pattern_id,
        service_date=payload.service_date,
        public_identifier=payload.public_identifier,
        operational_status=payload.operational_status,
        delay_minutes=payload.delay_minutes,
        version=payload.version,
        stops=[
            TripStopProjectionInput(
                stop_id=stop.stop_id,
                position=stop.position,
                scheduled_departure_at=stop.scheduled_departure_at,
                effective_departure_at=stop.effective_departure_at,
            )
            for stop in payload.stops
        ],
    )


def ingest_line_schedule_from_core(
    line_id: uuid.UUID,
    *,
    service_date: date | None = None,
    client: CoreScheduleClient | None = None,
    clock: Clock = default_clock,
) -> list[TripScheduleProjection]:
    """Pull one line's published dated schedule from core-backend and sync trip projections (FR-050, FR-051)."""
    now = clock.now()
    target_date = service_date if service_date is not None else operating_today(now)
    owns_client = client is None
    active_client = client or CoreScheduleClient()
    try:
        core_trips = active_client.fetch_line_trips(line_id, service_date=target_date)
    finally:
        if owns_client:
            active_client.close()

    synced: list[TripScheduleProjection] = []
    active_trip_ids: set[uuid.UUID] = set()
    if core_trips:
        for trip_payload in core_trips:
            active_trip_ids.add(trip_payload.trip_id)
            synced.append(sync_trip_projection(_trip_input_from_core_payload(trip_payload), clock=clock))

    # Any previously projected trips on this (line_id, service_date) absent from the active schedule were retired.
    retired_projections = list(
        TripScheduleProjection.objects.filter(line_id=line_id, service_date=target_date).exclude(
            trip_id__in=active_trip_ids
        )
    )
    for retired in retired_projections:
        with transaction.atomic():
            locked = TripScheduleProjection.objects.select_for_update().get(id=retired.id)
            locked.operational_status = OperationalStatus.CANCELLED
            locked.is_stale = False
            locked.last_synced_at = now
            locked.save(update_fields=["operational_status", "is_stale", "last_synced_at", "updated_at"])
            recalculate_trip_occupancy_estimate(locked.trip_id, locked.service_date, clock=clock)

    return synced


def ingest_core_schedules_for_date(
    service_date: date | None = None,
    *,
    client: CoreScheduleClient | None = None,
    clock: Clock = default_clock,
) -> list[TripScheduleProjection]:
    """Pull all active lines and their dated schedules from core-backend into local projections (FR-050)."""
    target_date = service_date if service_date is not None else operating_today(clock.now())
    owns_client = client is None
    active_client = client or CoreScheduleClient()
    try:
        line_ids = active_client.fetch_active_line_ids()
        synced_all: list[TripScheduleProjection] = []
        for line_id in line_ids:
            synced_all.extend(
                ingest_line_schedule_from_core(
                    line_id,
                    service_date=target_date,
                    client=active_client,
                    clock=clock,
                )
            )
        return synced_all
    finally:
        if owns_client:
            active_client.close()


_VEHICLE_TYPE_PATTERN = re.compile(VEHICLE_TYPE_CODE_REGEX)


def _validate_positive_capacity(capacity: int) -> int:
    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0 or capacity > MAX_VEHICLE_CAPACITY:
        raise InvalidCapacityError()
    return capacity


def _validate_vehicle_type_code(vehicle_type_code: str) -> str:
    normalized = vehicle_type_code.strip()
    if not _VEHICLE_TYPE_PATTERN.fullmatch(normalized):
        raise InvalidCapacityError()
    return normalized


def _upsert_vehicle_type_capacity_locked(
    normalized_code: str,
    *,
    validated_capacity: int,
    actor_id: uuid.UUID,
) -> tuple[VehicleTypeCapacity, int | None, int]:
    """Lock or atomically create VehicleTypeCapacity so concurrent first-creates never share version 1 (NFR-057)."""
    existing = VehicleTypeCapacity.objects.select_for_update().filter(vehicle_type_code=normalized_code).first()
    if existing is None:
        try:
            with transaction.atomic():
                created = VehicleTypeCapacity.objects.create(
                    vehicle_type_code=normalized_code,
                    capacity=validated_capacity,
                    version=1,
                    updated_by=actor_id,
                )
                return created, None, 1
        except IntegrityError:
            existing = VehicleTypeCapacity.objects.select_for_update().get(vehicle_type_code=normalized_code)

    previous_capacity = existing.capacity
    next_version = existing.version + 1
    existing.capacity = validated_capacity
    existing.version = next_version
    existing.updated_by = actor_id
    existing.save(update_fields=["capacity", "version", "updated_by", "updated_at"])
    return existing, previous_capacity, next_version


def _upsert_trip_capacity_override_locked(
    trip_id: uuid.UUID,
    service_date: date,
    *,
    validated_capacity: int,
    vehicle_type_code: str | None,
    actor_id: uuid.UUID,
) -> tuple[TripCapacity, int | None, int]:
    """Lock or atomically create TripCapacity override so concurrent first-creates serialize version and audit."""
    existing = TripCapacity.objects.select_for_update().filter(trip_id=trip_id, service_date=service_date).first()
    if existing is None:
        try:
            with transaction.atomic():
                created = TripCapacity.objects.create(
                    trip_id=trip_id,
                    service_date=service_date,
                    capacity=validated_capacity,
                    source=TripCapacity.Source.TRIP_OVERRIDE,
                    vehicle_type_code=vehicle_type_code,
                    version=1,
                    updated_by=actor_id,
                )
                return created, None, 1
        except IntegrityError:
            existing = TripCapacity.objects.select_for_update().get(trip_id=trip_id, service_date=service_date)

    previous_capacity = existing.capacity
    next_version = existing.version + 1
    existing.capacity = validated_capacity
    existing.source = TripCapacity.Source.TRIP_OVERRIDE
    existing.vehicle_type_code = vehicle_type_code
    existing.version = next_version
    existing.updated_by = actor_id
    existing.save(update_fields=["capacity", "source", "vehicle_type_code", "version", "updated_by", "updated_at"])
    return existing, previous_capacity, next_version


@transaction.atomic
def set_vehicle_type_capacity(
    vehicle_type_code: str,
    *,
    capacity: int,
    actor_id: uuid.UUID,
    correlation_id: str = "",
    clock: Clock = default_clock,
) -> VehicleTypeCapacity:
    """Set default capacity for a vehicle type and refresh current/future non-overridden trips (FR-054, FR-103)."""
    normalized_code = _validate_vehicle_type_code(vehicle_type_code)
    validated_capacity = _validate_positive_capacity(capacity)
    now = clock.now()
    today = operating_today(now)

    veh_cap, previous_capacity, next_version = _upsert_vehicle_type_capacity_locked(
        normalized_code,
        validated_capacity=validated_capacity,
        actor_id=actor_id,
    )

    StaffAuditLog.objects.create(
        actor_id=actor_id,
        action="SET_VEHICLE_TYPE_CAPACITY",
        entity_type="VEHICLE_TYPE",
        entity_id=normalized_code,
        changes={"previousCapacity": previous_capacity, "capacity": validated_capacity, "version": next_version},
        correlation_id=correlation_id,
        occurred_at=now,
    )

    # Refresh only current and future service dates; historical snapshots remain untouched (FR-103, A-03 §2.4).
    overridden_trip_keys = set(
        TripCapacity.objects.filter(
            source=TripCapacity.Source.TRIP_OVERRIDE,
            service_date__gte=today,
        ).values_list("trip_id", "service_date")
    )
    matching_trips = list(
        TripScheduleProjection.objects.filter(
            vehicle_type_code=normalized_code,
            service_date__gte=today,
        )
        .order_by("trip_id", "service_date")
        .values_list("trip_id", "service_date")
    )
    for trip_id, service_date in matching_trips:
        if (trip_id, service_date) not in overridden_trip_keys:
            recalculate_trip_occupancy_estimate(trip_id, service_date, clock=clock)

    return veh_cap


@transaction.atomic
def set_trip_capacity_override(
    trip_id: uuid.UUID,
    service_date: date,
    *,
    capacity: int,
    actor_id: uuid.UUID,
    correlation_id: str = "",
    clock: Clock = default_clock,
) -> TripCapacity:
    """Configure a dated per-trip capacity override taking precedence over vehicle type defaults (FR-054)."""
    validated_capacity = _validate_positive_capacity(capacity)
    if not TripScheduleProjection.objects.filter(trip_id=trip_id, service_date=service_date).exists():
        raise TripOccupancyNotFound()

    now = clock.now()

    # Lock the trip's OccupancyEstimate anchor first so concurrent vehicle-type refreshes cannot overwrite it.
    _lock_or_create_estimate(trip_id, service_date, now=now)

    projection = TripScheduleProjection.objects.filter(trip_id=trip_id, service_date=service_date).first()
    if projection is None:
        raise TripOccupancyNotFound()
    vehicle_type_code = projection.vehicle_type_code

    trip_cap, previous_capacity, next_version = _upsert_trip_capacity_override_locked(
        trip_id,
        service_date,
        validated_capacity=validated_capacity,
        vehicle_type_code=vehicle_type_code,
        actor_id=actor_id,
    )

    StaffAuditLog.objects.create(
        actor_id=actor_id,
        action="SET_TRIP_CAPACITY_OVERRIDE",
        entity_type="TRIP",
        entity_id=str(trip_id),
        changes={
            "serviceDate": service_date.isoformat(),
            "previousCapacity": previous_capacity,
            "capacity": validated_capacity,
            "version": next_version,
        },
        correlation_id=correlation_id,
        occurred_at=now,
    )

    recalculate_trip_occupancy_estimate(trip_id, service_date, clock=clock)
    return trip_cap
