import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("network", "0002_routepattern_patternstop"),
    ]

    operations = [
        migrations.CreateModel(
            name="Disruption",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "disruption_type",
                    models.CharField(
                        choices=[
                            ("DELAY", "Delay"),
                            ("CANCELLATION", "Cancellation"),
                            ("DIVERSION", "Diversion"),
                            ("OTHER", "Other"),
                        ],
                        max_length=16,
                    ),
                ),
                ("title", models.CharField(max_length=160)),
                ("description", models.TextField(blank=True, default="")),
                ("delay_minutes", models.PositiveIntegerField(blank=True, null=True)),
                (
                    "status",
                    models.CharField(
                        choices=[("PLANNED", "Planned"), ("ACTIVE", "Active"), ("CLOSED", "Closed")],
                        default="ACTIVE",
                        max_length=16,
                    ),
                ),
                ("effective_from", models.DateTimeField()),
                ("effective_to", models.DateTimeField(blank=True, null=True)),
                (
                    "source",
                    models.CharField(
                        choices=[("STAFF", "Staff"), ("SIMULATOR", "Simulator")],
                        default="STAFF",
                        max_length=16,
                    ),
                ),
                ("version", models.PositiveIntegerField(default=1)),
                ("author_id", models.UUIDField()),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "disruptions",
                "constraints": [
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
                        condition=models.Q(effective_to__isnull=True)
                        | models.Q(effective_to__gt=models.F("effective_from")),
                        name="ck_disruptions_effective_period_valid",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(version__gte=1),
                        name="ck_disruptions_version_positive",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="DisruptionScope",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "target_type",
                    models.CharField(
                        choices=[("LINE", "Line"), ("STOP", "Stop"), ("TRIP", "Trip")],
                        max_length=16,
                    ),
                ),
                ("trip_id", models.UUIDField(blank=True, null=True)),
                (
                    "disruption",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scopes",
                        to="disruptions.disruption",
                    ),
                ),
                (
                    "line",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="disruption_scopes",
                        to="network.line",
                    ),
                ),
                (
                    "stop",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="disruption_scopes",
                        to="network.stop",
                    ),
                ),
            ],
            options={
                "db_table": "disruption_scopes",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(target_type__in=["LINE", "STOP", "TRIP"]),
                        name="ck_disruption_scopes_target_type",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(line__isnull=False, stop__isnull=True, target_type="LINE", trip_id__isnull=True)
                            | models.Q(line__isnull=True, stop__isnull=False, target_type="STOP", trip_id__isnull=True)
                            | models.Q(line__isnull=True, stop__isnull=True, target_type="TRIP", trip_id__isnull=False)
                        ),
                        name="ck_disruption_scopes_target_consistency",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(line__isnull=False),
                        fields=("disruption", "line"),
                        name="uq_disruption_scopes_line",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(stop__isnull=False),
                        fields=("disruption", "stop"),
                        name="uq_disruption_scopes_stop",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(trip_id__isnull=False),
                        fields=("disruption", "trip_id"),
                        name="uq_disruption_scopes_trip",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="DisruptionChange",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "action",
                    models.CharField(
                        choices=[("REGISTERED", "Registered"), ("UPDATED", "Updated"), ("CLOSED", "Closed")],
                        max_length=16,
                    ),
                ),
                ("actor_id", models.UUIDField()),
                (
                    "source",
                    models.CharField(
                        choices=[("STAFF", "Staff"), ("SIMULATOR", "Simulator")],
                        default="STAFF",
                        max_length=16,
                    ),
                ),
                ("correlation_id", models.CharField(blank=True, default="", max_length=128)),
                ("occurred_at", models.DateTimeField()),
                ("snapshot", models.JSONField()),
                (
                    "disruption",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="changes",
                        to="disruptions.disruption",
                    ),
                ),
            ],
            options={
                "db_table": "disruption_changes",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(action__in=["REGISTERED", "UPDATED", "CLOSED"]),
                        name="ck_disruption_changes_action",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(source__in=["STAFF", "SIMULATOR"]),
                        name="ck_disruption_changes_source",
                    ),
                ],
            },
        ),
    ]
