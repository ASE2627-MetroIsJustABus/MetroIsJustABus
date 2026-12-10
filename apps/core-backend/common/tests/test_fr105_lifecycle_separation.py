"""FR-105: routine operational changes do not overwrite stable network definitions or required history.

Stable data: Line, Stop, RoutePattern, PatternStop, Schedule, ScheduleVariant, ScheduledTrip, StopTime.
Operational data: Disruption, DisruptionScope, DisruptionChange and the derived trip operational state.
Classification: docs/architecture/data-lifecycles.json (structural guards in tests/architecture).
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from django.db.models import Model, ProtectedError
from django.forms.models import model_to_dict
from rest_framework.test import APIClient

from disruptions.models import Disruption, DisruptionChange, DisruptionScope
from disruptions.services import close_disruption, extend_disruption, register_disruption, update_disruption
from network.models import Line, PatternStop, RoutePattern, Stop
from network.services import deactivate_line, deactivate_stop, set_line_pattern_stops
from outbox.models import OutboxEvent
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant, StopTime
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-105")]

SERVICE_DATE = date(2026, 12, 10)
STABLE_MODELS: tuple[type[Model], ...] = (
    Line,
    Stop,
    RoutePattern,
    PatternStop,
    Schedule,
    ScheduleVariant,
    ScheduledTrip,
    StopTime,
)
OPERATIONAL_ROUTING_PREFIXES = ("core.disruption.", "core.trip.")


def _seed_published_network() -> tuple[Line, list[Stop], ScheduledTrip]:
    line = Line.objects.create(code="L105", name="Line 105")
    stops = [Stop.objects.create(code=f"S105-{i}", name=f"Stop 105-{i}") for i in range(3)]
    pattern = set_line_pattern_stops(line, direction_label="Outbound", stop_ids=[s.id for s in stops])
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    schedule = create_schedule(
        line=line,
        name="L105 Timetable",
        valid_from=SERVICE_DATE,
        valid_to=SERVICE_DATE,
        variants=[
            VariantSpec(
                code="DAY",
                name="Service Day",
                condition_type=ScheduleVariant.ConditionType.WEEKLY.value,
                weekdays=[SERVICE_DATE.isoweekday()],
            )
        ],
    )
    variant = schedule.variants.get(code="DAY")
    trip = create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier="T105",
        start_time=time(8, 0),
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_id, arrival_offset_minutes=offset, departure_offset_minutes=offset)
            for ps_id, offset in zip(pattern_stop_ids, (0, 10, 20), strict=True)
        ],
    )
    publish_schedule(schedule)
    return line, stops, trip


def _stable_snapshot() -> dict[str, list[dict[str, Any]]]:
    """Every column (including version and updated_at) of every stable row, keyed by model."""
    snapshot: dict[str, list[dict[str, Any]]] = {}
    for model in STABLE_MODELS:
        rows = []
        for obj in model.objects.order_by("id"):
            row = model_to_dict(obj)
            row["id"] = obj.pk
            row["created_at"] = obj.created_at
            row["updated_at"] = obj.updated_at
            rows.append(row)
        snapshot[model.__name__] = rows
    return snapshot


def _planned_times(client: APIClient, line: Line) -> list[list[tuple[str, str]]]:
    resp = client.get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={SERVICE_DATE.isoformat()}")
    assert resp.status_code == 200
    return [[(st["arrivalTime"], st["departureTime"]) for st in trip["stopTimes"]] for trip in resp.json()["trips"]]


def test_disruption_lifecycle_leaves_stable_network_rows_unchanged_and_keeps_history() -> None:
    line, stops, trip = _seed_published_network()
    visitor = APIClient()
    planned_before = _planned_times(visitor, line)
    stable_before = _stable_snapshot()
    OutboxEvent.objects.all().delete()

    actor = uuid.uuid4()
    start = datetime(2026, 12, 10, 7, 0, tzinfo=UTC)
    disruption = register_disruption(
        author_id=actor,
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Roadworks",
        delay_minutes=5,
        effective_from=start,
        effective_to=start + timedelta(hours=2),
        line_ids=[line.id],
        stop_ids=[stops[1].id],
        trip_ids=[trip.id],
    )
    update_disruption(disruption_id=disruption.id, actor_id=actor, delay_minutes=15, stop_ids=[stops[2].id])
    extend_disruption(disruption_id=disruption.id, actor_id=actor, effective_to=start + timedelta(hours=4))
    close_disruption(disruption_id=disruption.id, actor_id=actor)

    # Stable definitions: byte-for-byte identical, including version and updated_at.
    assert _stable_snapshot() == stable_before
    assert _planned_times(visitor, line) == planned_before

    # Operational history: one append-only record per change, the prior snapshots preserved.
    changes = list(DisruptionChange.objects.filter(disruption_id=disruption.id).order_by("occurred_at", "created_at"))
    assert [c.action for c in changes] == ["REGISTERED", "UPDATED", "UPDATED", "CLOSED"]
    assert changes[0].snapshot["delayMinutes"] == 5
    assert changes[1].snapshot["delayMinutes"] == 15
    assert Disruption.objects.get(id=disruption.id).version == 4

    # Interfaces: an operational change is announced as disruption/trip events, never as a network change.
    routing_keys = set(OutboxEvent.objects.values_list("routing_key", flat=True))
    assert "core.disruption.created" in routing_keys
    assert "core.disruption.closed" in routing_keys
    assert all(key.startswith(OPERATIONAL_ROUTING_PREFIXES) for key in routing_keys), routing_keys


def test_active_disruption_overlays_expected_times_without_rewriting_planned_times() -> None:
    line, _, trip = _seed_published_network()
    stop_times_before = list(
        StopTime.objects.filter(scheduled_trip=trip)
        .order_by("arrival_offset_minutes")
        .values_list("arrival_offset_minutes", "departure_offset_minutes")
    )
    register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Signal fault",
        delay_minutes=7,
        effective_from=datetime(2026, 12, 10, 7, 0, tzinfo=UTC),
        effective_to=datetime(2026, 12, 10, 10, 0, tzinfo=UTC),
        trip_ids=[trip.id],
    )

    resp = APIClient().get(f"/api/core/v1/lines/{line.id}/schedule?serviceDate={SERVICE_DATE.isoformat()}")
    assert resp.status_code == 200
    [served] = resp.json()["trips"]
    assert served["operationalStatus"] == "DELAYED"
    assert [(st["departureTime"], st["expectedDepartureTime"]) for st in served["stopTimes"]] == [
        ("08:00:00", "08:07:00"),
        ("08:10:00", "08:17:00"),
        ("08:20:00", "08:27:00"),
    ]
    assert (
        list(
            StopTime.objects.filter(scheduled_trip=trip)
            .order_by("arrival_offset_minutes")
            .values_list("arrival_offset_minutes", "departure_offset_minutes")
        )
        == stop_times_before
    )


def test_stable_deactivation_preserves_operational_history_and_references() -> None:
    line, stops, _ = _seed_published_network()
    actor = uuid.uuid4()
    disruption = register_disruption(
        author_id=actor,
        disruption_type=Disruption.DisruptionType.OTHER.value,
        title="Event closure",
        effective_from=datetime(2026, 12, 10, 7, 0, tzinfo=UTC),
        effective_to=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        line_ids=[line.id],
        stop_ids=[stops[0].id],
    )
    close_disruption(disruption_id=disruption.id, actor_id=actor)
    history_before = list(DisruptionChange.objects.order_by("created_at").values())
    scopes_before = list(DisruptionScope.objects.order_by("created_at").values())

    deactivate_line(line)
    deactivate_stop(stops[0])

    assert list(DisruptionChange.objects.order_by("created_at").values()) == history_before
    assert list(DisruptionScope.objects.order_by("created_at").values()) == scopes_before
    line.refresh_from_db()
    assert line.status == Line.Status.INACTIVE  # deactivated, still addressable by operational history


def test_stable_rows_referenced_by_operational_history_cannot_be_hard_deleted() -> None:
    line, stops, _ = _seed_published_network()
    register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER.value,
        title="Closure",
        effective_from=datetime(2026, 12, 10, 7, 0, tzinfo=UTC),
        effective_to=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        stop_ids=[stops[0].id],
    )
    with pytest.raises(ProtectedError):
        stops[0].delete()
    with pytest.raises(ProtectedError):
        line.delete()
    assert DisruptionScope.objects.filter(stop=stops[0]).exists()
