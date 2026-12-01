from django.db import models

from common.models import BaseModel
from network.models import Line, Stop


class Disruption(BaseModel):
    """Operational disruption registered by staff (DES-01, FR-090, A-02)."""

    class DisruptionType(models.TextChoices):
        DELAY = "DELAY", "Delay"
        CANCELLATION = "CANCELLATION", "Cancellation"
        DIVERSION = "DIVERSION", "Diversion"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        ACTIVE = "ACTIVE", "Active"
        CLOSED = "CLOSED", "Closed"

    class Source(models.TextChoices):
        STAFF = "STAFF", "Staff"
        SIMULATOR = "SIMULATOR", "Simulator"

    disruption_type = models.CharField(max_length=16, choices=DisruptionType.choices)
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True, default="")
    delay_minutes = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    effective_from = models.DateTimeField()
    effective_to = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.STAFF)
    version = models.PositiveIntegerField(default=1)
    author_id = models.UUIDField()
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "disruptions"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(disruption_type__in=["DELAY", "CANCELLATION", "DIVERSION", "OTHER"]),
                name="ck_disruptions_type",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["PLANNED", "ACTIVE", "CLOSED"]),
                name="ck_disruptions_status",
            ),
            models.CheckConstraint(
                condition=models.Q(source__in=["STAFF", "SIMULATOR"]),
                name="ck_disruptions_source",
            ),
            models.CheckConstraint(
                condition=~models.Q(title=""),
                name="ck_disruptions_title_non_empty",
            ),
            models.CheckConstraint(
                condition=models.Q(delay_minutes__isnull=True) | models.Q(delay_minutes__gte=1),
                name="ck_disruptions_delay_minutes_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True) | models.Q(effective_to__gt=models.F("effective_from")),
                name="ck_disruptions_effective_period_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1),
                name="ck_disruptions_version_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"Disruption(id={self.id}, type={self.disruption_type}, status={self.status})"


class DisruptionScope(BaseModel):
    """Target entity affected by a disruption (DES-01, FR-090, FR-091)."""

    class TargetType(models.TextChoices):
        LINE = "LINE", "Line"
        STOP = "STOP", "Stop"
        TRIP = "TRIP", "Trip"

    disruption = models.ForeignKey(Disruption, on_delete=models.PROTECT, related_name="scopes")
    target_type = models.CharField(max_length=16, choices=TargetType.choices)
    line = models.ForeignKey(Line, null=True, blank=True, on_delete=models.PROTECT, related_name="disruption_scopes")
    stop = models.ForeignKey(Stop, null=True, blank=True, on_delete=models.PROTECT, related_name="disruption_scopes")
    trip_id = models.UUIDField(null=True, blank=True)

    class Meta:
        db_table = "disruption_scopes"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(target_type__in=["LINE", "STOP", "TRIP"]),
                name="ck_disruption_scopes_target_type",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(target_type="LINE", line__isnull=False, stop__isnull=True, trip_id__isnull=True)
                    | models.Q(target_type="STOP", line__isnull=True, stop__isnull=False, trip_id__isnull=True)
                    | models.Q(target_type="TRIP", line__isnull=True, stop__isnull=True, trip_id__isnull=False)
                ),
                name="ck_disruption_scopes_target_consistency",
            ),
            models.UniqueConstraint(
                fields=["disruption", "line"],
                condition=models.Q(line__isnull=False),
                name="uq_disruption_scopes_line",
            ),
            models.UniqueConstraint(
                fields=["disruption", "stop"],
                condition=models.Q(stop__isnull=False),
                name="uq_disruption_scopes_stop",
            ),
            models.UniqueConstraint(
                fields=["disruption", "trip_id"],
                condition=models.Q(trip_id__isnull=False),
                name="uq_disruption_scopes_trip",
            ),
        ]

    def __str__(self) -> str:
        return f"DisruptionScope(disruption_id={self.disruption_id}, target_type={self.target_type})"


class DisruptionChange(BaseModel):
    """Append-only disruption change and authorship log (DES-01, FR-095, NFR-057, A-02)."""

    class Action(models.TextChoices):
        REGISTERED = "REGISTERED", "Registered"
        UPDATED = "UPDATED", "Updated"
        CLOSED = "CLOSED", "Closed"

    disruption = models.ForeignKey(Disruption, on_delete=models.PROTECT, related_name="changes")
    action = models.CharField(max_length=16, choices=Action.choices)
    actor_id = models.UUIDField()
    source = models.CharField(max_length=16, choices=Disruption.Source.choices, default=Disruption.Source.STAFF)
    correlation_id = models.CharField(max_length=128, blank=True, default="")
    occurred_at = models.DateTimeField()
    snapshot = models.JSONField()

    class Meta:
        db_table = "disruption_changes"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(action__in=["REGISTERED", "UPDATED", "CLOSED"]),
                name="ck_disruption_changes_action",
            ),
            models.CheckConstraint(
                condition=models.Q(source__in=["STAFF", "SIMULATOR"]),
                name="ck_disruption_changes_source",
            ),
        ]

    def __str__(self) -> str:
        return f"DisruptionChange(disruption_id={self.disruption_id}, action={self.action})"
