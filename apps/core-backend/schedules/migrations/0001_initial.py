import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("network", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Holiday",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("service_date", models.DateField(unique=True)),
                ("name", models.CharField(max_length=120)),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "Active"), ("INACTIVE", "Inactive")],
                        default="ACTIVE",
                        max_length=16,
                    ),
                ),
            ],
            options={
                "db_table": "holidays",
                "constraints": [
                    models.CheckConstraint(condition=~models.Q(name=""), name="ck_holidays_name_non_empty"),
                    models.CheckConstraint(
                        condition=models.Q(status__in=["ACTIVE", "INACTIVE"]),
                        name="ck_holidays_status",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Schedule",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "status",
                    models.CharField(
                        choices=[("DRAFT", "Draft"), ("PUBLISHED", "Published"), ("RETIRED", "Retired")],
                        default="DRAFT",
                        max_length=16,
                    ),
                ),
                ("valid_from", models.DateField(blank=True, null=True)),
                ("valid_to", models.DateField(blank=True, null=True)),
                ("published_at", models.DateTimeField(blank=True, null=True)),
                ("retired_at", models.DateTimeField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "line",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="schedules",
                        to="network.line",
                    ),
                ),
            ],
            options={
                "db_table": "schedules",
                "constraints": [
                    models.CheckConstraint(condition=~models.Q(name=""), name="ck_schedules_name_non_empty"),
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
                    models.UniqueConstraint(fields=("line", "revision"), name="uq_schedules_line_revision"),
                ],
            },
        ),
        migrations.CreateModel(
            name="ScheduleVariant",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=50)),
                ("name", models.CharField(max_length=120)),
                (
                    "condition_type",
                    models.CharField(
                        choices=[("WEEKLY", "Weekly"), ("HOLIDAY", "Holiday"), ("SPECIAL_DATE", "Special Date")],
                        max_length=16,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "Active"), ("INACTIVE", "Inactive")],
                        default="ACTIVE",
                        max_length=16,
                    ),
                ),
                ("weekdays", models.JSONField(blank=True, default=list)),
                ("holiday_dates", models.JSONField(blank=True, default=list)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("end_date", models.DateField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "schedule",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="variants",
                        to="schedules.schedule",
                    ),
                ),
            ],
            options={
                "db_table": "schedule_variants",
                "constraints": [
                    models.CheckConstraint(condition=~models.Q(code=""), name="ck_schedule_variants_code_non_empty"),
                    models.CheckConstraint(condition=~models.Q(name=""), name="ck_schedule_variants_name_non_empty"),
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
                    models.UniqueConstraint(fields=("schedule", "code"), name="uq_schedule_variants_schedule_code"),
                ],
            },
        ),
    ]
