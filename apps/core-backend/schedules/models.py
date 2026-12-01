from django.db import models

from common.models import BaseModel
from network.models import Line, NetworkStatus


class Holiday(BaseModel):
    """Named calendar holiday service date used by HOLIDAY schedule variants (FR-072, A-01)."""

    Status = NetworkStatus

    service_date = models.DateField(unique=True)
    name = models.CharField(max_length=120)
    status = models.CharField(max_length=16, choices=NetworkStatus.choices, default=NetworkStatus.ACTIVE)

    class Meta:
        db_table = "holidays"
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(name=""),
                name="ck_holidays_name_non_empty",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["ACTIVE", "INACTIVE"]),
                name="ck_holidays_status",
            ),
        ]

    def __str__(self) -> str:
        return f"Holiday(date={self.service_date}, name={self.name}, status={self.status})"


class Schedule(BaseModel):
    """Versioned line timetable revision with date-validity window (DES-01, FR-072, A-01)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        RETIRED = "RETIRED", "Retired"

    line = models.ForeignKey(Line, on_delete=models.PROTECT, related_name="schedules")
    name = models.CharField(max_length=160)
    revision = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "schedules"
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(name=""),
                name="ck_schedules_name_non_empty",
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1),
                name="ck_schedules_revision_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["DRAFT", "PUBLISHED", "RETIRED"]),
                name="ck_schedules_status",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1),
                name="ck_schedules_version_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(valid_from__isnull=True)
                    | models.Q(valid_to__isnull=True)
                    | models.Q(valid_to__gte=models.F("valid_from"))
                ),
                name="ck_schedules_validity_dates",
            ),
            models.UniqueConstraint(
                fields=["line", "revision"],
                name="uq_schedules_line_revision",
            ),
        ]

    def __str__(self) -> str:
        return f"Schedule(id={self.id}, line_id={self.line_id}, rev={self.revision}, status={self.status})"


class ScheduleVariant(BaseModel):
    """Operating-condition variant within a schedule revision (DES-01, FR-072, A-01)."""

    class ConditionType(models.TextChoices):
        WEEKLY = "WEEKLY", "Weekly"
        HOLIDAY = "HOLIDAY", "Holiday"
        SPECIAL_DATE = "SPECIAL_DATE", "Special Date"

    Status = NetworkStatus

    schedule = models.ForeignKey(Schedule, on_delete=models.PROTECT, related_name="variants")
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=120)
    condition_type = models.CharField(max_length=16, choices=ConditionType.choices)
    status = models.CharField(max_length=16, choices=NetworkStatus.choices, default=NetworkStatus.ACTIVE)
    weekdays = models.JSONField(default=list, blank=True)
    holiday_dates = models.JSONField(default=list, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "schedule_variants"
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(code=""),
                name="ck_schedule_variants_code_non_empty",
            ),
            models.CheckConstraint(
                condition=~models.Q(name=""),
                name="ck_schedule_variants_name_non_empty",
            ),
            models.CheckConstraint(
                condition=models.Q(condition_type__in=["WEEKLY", "HOLIDAY", "SPECIAL_DATE"]),
                name="ck_schedule_variants_condition_type",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["ACTIVE", "INACTIVE"]),
                name="ck_schedule_variants_status",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1),
                name="ck_schedule_variants_version_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        condition_type="SPECIAL_DATE",
                        start_date__isnull=False,
                        end_date__isnull=False,
                        end_date__gte=models.F("start_date"),
                    )
                    | models.Q(
                        condition_type__in=["WEEKLY", "HOLIDAY"],
                        start_date__isnull=True,
                        end_date__isnull=True,
                    )
                ),
                name="ck_schedule_variants_dates_consistent",
            ),
            models.UniqueConstraint(
                fields=["schedule", "code"],
                name="uq_schedule_variants_schedule_code",
            ),
        ]

    def __str__(self) -> str:
        return f"ScheduleVariant(id={self.id}, code={self.code}, type={self.condition_type}, status={self.status})"
