import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("network", "0002_routepattern_patternstop"),
        ("schedules", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="ScheduledTrip",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("public_identifier", models.CharField(max_length=64)),
                ("start_time", models.TimeField()),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "Active"), ("INACTIVE", "Inactive")],
                        default="ACTIVE",
                        max_length=16,
                    ),
                ),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "pattern",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scheduled_trips",
                        to="network.routepattern",
                    ),
                ),
                (
                    "variant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="trips",
                        to="schedules.schedulevariant",
                    ),
                ),
            ],
            options={
                "db_table": "scheduled_trips",
            },
        ),
        migrations.CreateModel(
            name="StopTime",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("arrival_offset_minutes", models.PositiveIntegerField()),
                ("departure_offset_minutes", models.PositiveIntegerField()),
                (
                    "pattern_stop",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stop_times",
                        to="network.patternstop",
                    ),
                ),
                (
                    "scheduled_trip",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stop_times",
                        to="schedules.scheduledtrip",
                    ),
                ),
            ],
            options={
                "db_table": "stop_times",
            },
        ),
        migrations.AddConstraint(
            model_name="scheduledtrip",
            constraint=models.CheckConstraint(
                condition=models.Q(("public_identifier", ""), _negated=True),
                name="ck_scheduled_trips_identifier_non_empty",
            ),
        ),
        migrations.AddConstraint(
            model_name="scheduledtrip",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["ACTIVE", "INACTIVE"])),
                name="ck_scheduled_trips_status",
            ),
        ),
        migrations.AddConstraint(
            model_name="scheduledtrip",
            constraint=models.CheckConstraint(
                condition=models.Q(("version__gte", 1)),
                name="ck_scheduled_trips_version_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="scheduledtrip",
            constraint=models.UniqueConstraint(
                fields=("variant", "public_identifier"),
                name="uq_scheduled_trips_variant_identifier",
            ),
        ),
        migrations.AddConstraint(
            model_name="stoptime",
            constraint=models.CheckConstraint(
                condition=models.Q(("departure_offset_minutes__gte", models.F("arrival_offset_minutes"))),
                name="ck_stop_times_arrival_lte_departure",
            ),
        ),
        migrations.AddConstraint(
            model_name="stoptime",
            constraint=models.UniqueConstraint(
                fields=("scheduled_trip", "pattern_stop"),
                name="uq_stop_times_trip_pattern_stop",
            ),
        ),
    ]
