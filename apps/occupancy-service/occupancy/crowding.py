"""Modular historical expected-crowding engine for FR-053 and A-11 (MET-44)."""

from __future__ import annotations

import statistics
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import OuterRef, Subquery

from common.clock import Clock, default_clock
from occupancy.models import (
    OccupancyEstimate,
    OperationalStatus,
    TripScheduleProjection,
    TripStopProjection,
)
from occupancy.services import resolve_completeness

DEFAULT_LOOKBACK_DAYS = 28
DEFAULT_MIN_SAMPLES = 3
DEFAULT_LOW_THRESHOLD = 0.50
DEFAULT_HIGH_THRESHOLD = 0.80


class CrowdingLevel(StrEnum):
    """Coarse public expected-crowding levels defined for FR-053 and A-11."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    UNKNOWN = "UNKNOWN"
    STALE = "STALE"


@dataclass(frozen=True)
class CrowdingPolicy:
    """Provisional historical grouping, sufficiency, and threshold parameters (FR-053)."""

    lookback_days: int = DEFAULT_LOOKBACK_DAYS
    min_samples: int = DEFAULT_MIN_SAMPLES
    low_threshold: float = DEFAULT_LOW_THRESHOLD
    high_threshold: float = DEFAULT_HIGH_THRESHOLD
    timezone_name: str = getattr(settings, "OPERATING_TIMEZONE", "Europe/Lisbon")


DEFAULT_CROWDING_POLICY = CrowdingPolicy()


@dataclass(frozen=True)
class ExpectedCrowdingResult:
    """Safe public expected-crowding DTO excluding numeric operational or personal data (A-11)."""

    trip_id: uuid.UUID
    service_date: date
    line_id: uuid.UUID | None
    expected_crowding: CrowdingLevel
    basis: str
    explanation: str
    computed_at: datetime
    is_historical_estimate: bool = True
    alighting_tracked: bool = False

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize only allowlisted public crowding fields (no capacity, boardings, or sample counts)."""
        return {
            "tripId": str(self.trip_id),
            "serviceDate": self.service_date.isoformat(),
            "lineId": str(self.line_id) if self.line_id is not None else None,
            "expectedCrowding": self.expected_crowding.value,
            "basis": self.basis,
            "isHistoricalEstimate": self.is_historical_estimate,
            "alightingTracked": self.alighting_tracked,
            "explanation": self.explanation,
            "computedAt": self.computed_at.isoformat().replace("+00:00", "Z"),
        }


def classify_day_type(service_date: date) -> str:
    """Classify a service date as WEEKDAY (Mon-Fri) or WEEKEND (Sat-Sun)."""
    return "WEEKEND" if service_date.weekday() >= 5 else "WEEKDAY"


def resolve_departure_hour_bucket(
    departure_at: datetime,
    *,
    timezone_name: str = "Europe/Lisbon",
) -> int:
    """Convert a UTC departure timestamp into its local operating hour bucket (0-23)."""
    local_dt = departure_at.astimezone(ZoneInfo(timezone_name))
    return local_dt.hour


def classify_crowding_level(utilization_ratio: float, policy: CrowdingPolicy) -> CrowdingLevel:
    """Map a mean historical boarding-to-capacity ratio to LOW, MEDIUM, or HIGH."""
    if utilization_ratio < policy.low_threshold:
        return CrowdingLevel.LOW
    if utilization_ratio < policy.high_threshold:
        return CrowdingLevel.MEDIUM
    return CrowdingLevel.HIGH


def compute_historical_crowding(
    historical_ratios: Sequence[float],
    *,
    is_stale: bool,
    is_cancelled: bool,
    policy: CrowdingPolicy,
) -> tuple[CrowdingLevel, str]:
    """Evaluate coarse crowding level and explanation while honoring STALE, CANCELLED, and min-sample rules."""
    if is_stale:
        return (
            CrowdingLevel.STALE,
            "Schedule or occupancy projection is stale; historical crowding cannot be recommended.",
        )
    if is_cancelled:
        return (
            CrowdingLevel.UNKNOWN,
            "Trip is cancelled; historical expected crowding is unavailable.",
        )
    if len(historical_ratios) < policy.min_samples:
        return (
            CrowdingLevel.UNKNOWN,
            "Insufficient historical boarding observations for this line, day type, and departure hour.",
        )

    mean_ratio = float(statistics.mean(historical_ratios))
    level = classify_crowding_level(mean_ratio, policy)
    return (
        level,
        "Historical boarding estimate based on matching line, day type, and departure hour; alighting is not tracked.",
    )


def _get_first_departure_hour(
    trip: TripScheduleProjection,
    *,
    timezone_name: str,
) -> int | None:
    """Resolve the local first-stop departure hour for a trip projection, or None if unavailable."""
    first_stop = (
        TripStopProjection.objects.filter(trip=trip)
        .order_by("position")
        .values_list("scheduled_departure_at", flat=True)
        .first()
    )
    if first_stop is None:
        return None
    return resolve_departure_hour_bucket(first_stop, timezone_name=timezone_name)


def select_matching_historical_ratios(
    trip: TripScheduleProjection,
    departure_hour: int,
    *,
    policy: CrowdingPolicy,
) -> list[float]:
    """Query historical boarding-to-capacity ratios for matching line, day type, and departure hour."""
    window_start = trip.service_date - timedelta(days=policy.lookback_days)
    window_end = trip.service_date - timedelta(days=1)
    target_day_type = classify_day_type(trip.service_date)

    first_departure_subquery = Subquery(
        TripStopProjection.objects.filter(trip_id=OuterRef("pk"))
        .order_by("position")
        .values("scheduled_departure_at")[:1]
    )
    candidate_rows = (
        TripScheduleProjection.objects.filter(
            line_id=trip.line_id,
            service_date__gte=window_start,
            service_date__lte=window_end,
        )
        .exclude(operational_status=OperationalStatus.CANCELLED)
        .annotate(first_scheduled_departure_at=first_departure_subquery)
        .values_list("trip_id", "service_date", "first_scheduled_departure_at")
    )
    matching_keys: list[tuple[uuid.UUID, date]] = []
    for candidate_trip_id, candidate_service_date, first_departure_at in candidate_rows:
        if classify_day_type(candidate_service_date) != target_day_type or first_departure_at is None:
            continue
        candidate_hour = resolve_departure_hour_bucket(first_departure_at, timezone_name=policy.timezone_name)
        if candidate_hour == departure_hour:
            matching_keys.append((candidate_trip_id, candidate_service_date))

    if not matching_keys:
        return []

    estimates = OccupancyEstimate.objects.filter(
        trip_id__in={key[0] for key in matching_keys},
        service_date__in={key[1] for key in matching_keys},
        completeness=OccupancyEstimate.Completeness.COMPLETE,
        capacity__gt=0,
        estimated_boardings__isnull=False,
    )
    key_set = set(matching_keys)
    ratios: list[float] = []
    for estimate in estimates:
        if (estimate.trip_id, estimate.service_date) not in key_set:
            continue
        if estimate.capacity and estimate.estimated_boardings is not None:
            ratios.append(float(estimate.estimated_boardings) / float(estimate.capacity))
    return ratios


def get_public_expected_crowding(
    trip_id: uuid.UUID,
    service_date: date,
    *,
    clock: Clock = default_clock,
    policy: CrowdingPolicy = DEFAULT_CROWDING_POLICY,
) -> ExpectedCrowdingResult:
    """Compute the public coarse expected-crowding result for an upcoming trip occurrence (FR-053)."""
    now = clock.now()
    trip = TripScheduleProjection.objects.filter(trip_id=trip_id, service_date=service_date).first()
    basis = f"{classify_day_type(service_date)} / {policy.lookback_days}d window"

    if trip is None:
        return ExpectedCrowdingResult(
            trip_id=trip_id,
            service_date=service_date,
            line_id=None,
            expected_crowding=CrowdingLevel.UNKNOWN,
            basis=basis,
            explanation="Trip projection is unavailable; expected crowding is unknown.",
            computed_at=now,
        )

    is_cancelled = trip.operational_status == OperationalStatus.CANCELLED
    is_stale_projection = (
        resolve_completeness(
            capacity=1,
            has_boarding_data=True,
            last_synced_at=trip.last_synced_at,
            now=now,
            service_date=trip.service_date,
            is_stale=trip.is_stale,
        )
        == OccupancyEstimate.Completeness.STALE
    )
    departure_hour = _get_first_departure_hour(trip, timezone_name=policy.timezone_name)
    if departure_hour is None:
        return ExpectedCrowdingResult(
            trip_id=trip_id,
            service_date=service_date,
            line_id=trip.line_id,
            expected_crowding=CrowdingLevel.STALE if is_stale_projection else CrowdingLevel.UNKNOWN,
            basis=basis,
            explanation=(
                "Schedule or occupancy projection is stale; historical crowding cannot be recommended."
                if is_stale_projection
                else "Trip stop schedule is unavailable; expected crowding is unknown."
            ),
            computed_at=now,
        )

    ratios = (
        []
        if (is_stale_projection or is_cancelled)
        else select_matching_historical_ratios(trip, departure_hour, policy=policy)
    )
    level, explanation = compute_historical_crowding(
        ratios,
        is_stale=is_stale_projection,
        is_cancelled=is_cancelled,
        policy=policy,
    )
    return ExpectedCrowdingResult(
        trip_id=trip_id,
        service_date=service_date,
        line_id=trip.line_id,
        expected_crowding=level,
        basis=f"{classify_day_type(service_date)} {departure_hour:02d}:00 / {policy.lookback_days}d window",
        explanation=explanation,
        computed_at=now,
    )
