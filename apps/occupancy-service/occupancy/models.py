from decimal import Decimal

from django.db import models

from common.models import BaseModel

MAX_VEHICLE_CAPACITY = 1000
VEHICLE_TYPE_CODE_REGEX = r"^[A-Za-z0-9_-]{1,64}$"


class OperationalStatus(models.TextChoices):
    ON_TIME = "ON_TIME"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"
    DIVERTED = "DIVERTED"


class TripScheduleProjection(BaseModel):
    """Local read projection of a dated core-backend trip (DES-01, NFR-004, NFR-032)."""

    trip_id = models.UUIDField()
    line_id = models.UUIDField()
    line_code = models.CharField(max_length=64, blank=True, default="")
    route_pattern_id = models.UUIDField(null=True, blank=True)
    service_date = models.DateField()
    public_identifier = models.CharField(max_length=64, blank=True, default="")
    vehicle_type_code = models.CharField(max_length=64, null=True, blank=True)
    operational_status = models.CharField(
        max_length=16,
        choices=OperationalStatus.choices,
        default=OperationalStatus.ON_TIME,
    )
    delay_minutes = models.PositiveIntegerField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    disruption_id = models.UUIDField(null=True, blank=True)
    disruption_version = models.PositiveIntegerField(default=0)
    status_updated_at = models.DateTimeField(null=True, blank=True)
    is_stale = models.BooleanField(default=False)
    last_synced_at = models.DateTimeField()

    class Meta:
        db_table = "trip_schedule_projections"
        constraints = [
            models.UniqueConstraint(fields=["trip_id", "service_date"], name="uq_trip_schedule_projections_trip_date"),
            models.CheckConstraint(
                condition=models.Q(operational_status__in=["ON_TIME", "DELAYED", "CANCELLED", "DIVERTED"]),
                name="ck_trip_schedule_projections_status",
            ),
            models.CheckConstraint(condition=models.Q(version__gte=1), name="ck_trip_schedule_projections_version"),
        ]
        indexes = [
            models.Index(fields=["service_date", "line_id"], name="ix_trip_proj_date_line"),
        ]


class TripStopProjection(BaseModel):
    """Local stop-departure projection for candidate trip matching under A-03."""

    trip = models.ForeignKey(TripScheduleProjection, on_delete=models.CASCADE, related_name="stop_projections")
    stop_id = models.UUIDField()
    position = models.PositiveIntegerField()
    scheduled_departure_at = models.DateTimeField()
    effective_departure_at = models.DateTimeField()

    class Meta:
        db_table = "trip_stop_projections"
        constraints = [
            models.UniqueConstraint(fields=["trip", "position"], name="uq_trip_stop_projections_trip_pos"),
            models.CheckConstraint(condition=models.Q(position__gte=1), name="ck_trip_stop_projections_pos_positive"),
        ]
        indexes = [
            models.Index(fields=["stop_id", "effective_departure_at"], name="ix_trip_stop_proj_stop_dep"),
        ]


class VehicleTypeCapacity(BaseModel):
    """Default configured capacity for a vehicle type (FR-054)."""

    vehicle_type_code = models.CharField(max_length=64, unique=True)
    capacity = models.PositiveIntegerField()
    version = models.PositiveIntegerField(default=1)
    updated_by = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "vehicle_type_capacities"
        constraints = [
            models.CheckConstraint(condition=~models.Q(vehicle_type_code=""), name="ck_veh_cap_code_non_empty"),
            models.CheckConstraint(
                condition=models.Q(capacity__gt=0) & models.Q(capacity__lte=MAX_VEHICLE_CAPACITY),
                name="ck_veh_cap_range",
            ),
            models.CheckConstraint(condition=models.Q(version__gte=1), name="ck_veh_cap_version_positive"),
        ]


class TripCapacity(BaseModel):
    """Stored total capacity for a scheduled trip (FR-050, FR-054, A-03 §2.4)."""

    class Source(models.TextChoices):
        TRIP_OVERRIDE = "TRIP_OVERRIDE"
        VEHICLE_TYPE = "VEHICLE_TYPE"

    trip_id = models.UUIDField()
    service_date = models.DateField()
    capacity = models.PositiveIntegerField()
    source = models.CharField(max_length=24, choices=Source.choices, default=Source.TRIP_OVERRIDE)
    vehicle_type_code = models.CharField(max_length=64, null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    updated_by = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "trip_capacities"
        constraints = [
            models.UniqueConstraint(fields=["trip_id", "service_date"], name="uq_trip_capacities_trip_date"),
            models.CheckConstraint(
                condition=models.Q(capacity__gt=0) & models.Q(capacity__lte=MAX_VEHICLE_CAPACITY),
                name="ck_trip_capacities_range",
            ),
            models.CheckConstraint(
                condition=models.Q(source__in=["TRIP_OVERRIDE", "VEHICLE_TYPE"]),
                name="ck_trip_capacities_source",
            ),
            models.CheckConstraint(condition=models.Q(version__gte=1), name="ck_trip_capacities_version_positive"),
        ]


class BoardingObservation(BaseModel):
    """Append-only deduplicated accepted-validation boarding observation (FR-051, FR-055, A-03)."""

    class AllocationMode(models.TextChoices):
        HISTORICAL_DEMAND = "HISTORICAL_DEMAND"
        EQUAL_SHARE = "EQUAL_SHARE"
        UNATTRIBUTED = "UNATTRIBUTED"

    event_id = models.UUIDField(unique=True)
    stop_id = models.UUIDField()
    validated_at = models.DateTimeField()
    received_at = models.DateTimeField()
    attributed = models.BooleanField(default=False)
    allocation_mode = models.CharField(
        max_length=24,
        choices=AllocationMode.choices,
        default=AllocationMode.UNATTRIBUTED,
    )
    rule_version = models.CharField(max_length=32, default="a03-v1")

    class Meta:
        db_table = "boarding_observations"
        ordering = ["-validated_at", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(allocation_mode__in=["HISTORICAL_DEMAND", "EQUAL_SHARE", "UNATTRIBUTED"]),
                name="ck_boarding_observations_mode",
            ),
        ]
        indexes = [
            models.Index(fields=["stop_id", "validated_at"], name="ix_boarding_obs_stop_time"),
        ]


class BoardingAttribution(BaseModel):
    """Append-only fractional attribution from an observation to a candidate trip (FR-051, A-03)."""

    observation = models.ForeignKey(BoardingObservation, on_delete=models.PROTECT, related_name="attributions")
    trip_id = models.UUIDField()
    service_date = models.DateField()
    line_id = models.UUIDField()
    weight = models.DecimalField(max_digits=7, decimal_places=6)
    attributed_boardings = models.DecimalField(max_digits=10, decimal_places=6)
    rule_version = models.CharField(max_length=32, default="a03-v1")

    class Meta:
        db_table = "boarding_attributions"
        constraints = [
            models.UniqueConstraint(
                fields=["observation", "trip_id", "service_date"],
                name="uq_boarding_attr_obs_trip",
            ),
            models.CheckConstraint(
                condition=models.Q(weight__gt=Decimal("0")) & models.Q(weight__lte=Decimal("1")),
                name="ck_boarding_attr_weight_range",
            ),
            models.CheckConstraint(
                condition=models.Q(attributed_boardings=models.F("weight")),
                name="ck_boarding_attr_equals_weight",
            ),
        ]
        indexes = [
            models.Index(fields=["trip_id", "service_date"], name="ix_boarding_attr_trip_date"),
        ]


class OccupancyEstimate(BaseModel):
    """Maintained capacity and boarding-derived occupancy estimate per trip (FR-050, FR-056, A-03 §2.4)."""

    class Completeness(models.TextChoices):
        COMPLETE = "COMPLETE"
        UNKNOWN_CAPACITY = "UNKNOWN_CAPACITY"
        NO_BOARDING_DATA = "NO_BOARDING_DATA"
        STALE = "STALE"

    trip_id = models.UUIDField()
    service_date = models.DateField()
    capacity = models.PositiveIntegerField(null=True, blank=True)
    capacity_source = models.CharField(max_length=24, null=True, blank=True)
    estimated_boardings = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        default=None,
    )
    estimated_available_capacity = models.PositiveIntegerField(null=True, blank=True)
    completeness = models.CharField(
        max_length=24,
        choices=Completeness.choices,
        default=Completeness.STALE,
    )
    is_estimated = models.BooleanField(default=True)
    alighting_tracked = models.BooleanField(default=False)
    as_of = models.DateTimeField()
    rule_version = models.CharField(max_length=32, default="a03-v1")
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "occupancy_estimates"
        constraints = [
            models.UniqueConstraint(fields=["trip_id", "service_date"], name="uq_occupancy_estimates_trip_date"),
            models.CheckConstraint(
                condition=models.Q(capacity__isnull=True)
                | (models.Q(capacity__gt=0) & models.Q(capacity__lte=MAX_VEHICLE_CAPACITY)),
                name="ck_occ_est_capacity_range",
            ),
            models.CheckConstraint(
                condition=models.Q(estimated_boardings__isnull=True) | models.Q(estimated_boardings__gte=Decimal("0")),
                name="ck_occ_est_boardings_non_neg",
            ),
            models.CheckConstraint(
                condition=models.Q(completeness__in=["COMPLETE", "UNKNOWN_CAPACITY", "NO_BOARDING_DATA", "STALE"]),
                name="ck_occ_est_completeness",
            ),
            models.CheckConstraint(condition=models.Q(is_estimated=True), name="ck_occ_est_must_be_estimated"),
            models.CheckConstraint(
                condition=models.Q(alighting_tracked=False),
                name="ck_occ_est_no_alighting_tracked",
            ),
            models.CheckConstraint(condition=models.Q(version__gte=1), name="ck_occ_est_version_positive"),
        ]


class HistoricalDemandWeight(BaseModel):
    """Historical demand share weights per stop, line, and UTC hour window (FR-051, A-03 §2.3)."""

    stop_id = models.UUIDField()
    line_id = models.UUIDField()
    window_start_hour = models.PositiveSmallIntegerField(default=0)
    window_end_hour = models.PositiveSmallIntegerField(default=24)
    weight = models.DecimalField(max_digits=10, decimal_places=4)

    class Meta:
        db_table = "historical_demand_weights"
        constraints = [
            models.UniqueConstraint(
                fields=["stop_id", "line_id", "window_start_hour", "window_end_hour"],
                name="uq_hist_demand_stop_line_window",
            ),
            models.CheckConstraint(condition=models.Q(weight__gt=Decimal("0")), name="ck_hist_demand_weight_positive"),
            models.CheckConstraint(
                condition=models.Q(window_start_hour__lt=models.F("window_end_hour"))
                & models.Q(window_end_hour__lte=24),
                name="ck_hist_demand_window_valid",
            ),
        ]


class StaffAuditLog(BaseModel):
    """Append-only staff audit log for capacity changes (NFR-057)."""

    actor_id = models.UUIDField()
    action = models.CharField(max_length=64)
    entity_type = models.CharField(max_length=64)
    entity_id = models.CharField(max_length=128)
    changes = models.JSONField(default=dict)
    correlation_id = models.CharField(max_length=128, blank=True, default="")
    occurred_at = models.DateTimeField()

    class Meta:
        db_table = "staff_audit_logs"
        ordering = ["-occurred_at", "-created_at"]


class InboxEvent(BaseModel):
    """Idempotency inbox table for consumed AMQP events (NFR-013, NFR-022)."""

    event_id = models.UUIDField(unique=True)
    event_type = models.CharField(max_length=128)
    occurred_at = models.DateTimeField()
    processed_at = models.DateTimeField()
    correlation_id = models.CharField(max_length=128, blank=True, default="")

    class Meta:
        db_table = "inbox_event"
        ordering = ["-processed_at", "-created_at"]


class LineProjectionLock(BaseModel):
    """Serialise authoritative reads and projection commits per line/date (NFR-014)."""

    line_id = models.UUIDField()
    service_date = models.DateField()
    requires_reconciliation = models.BooleanField(default=False)

    class Meta:
        db_table = "line_projection_locks"
        constraints = [models.UniqueConstraint(fields=["line_id", "service_date"], name="uq_line_projection_locks")]
