"""FR-103: schedule, trip and disruption history stays queryable after lifecycle changes (A-09, MET-80).

Scenarios: a published schedule superseded by a new revision, a disruption edited and closed, and the line it
affected deactivated. Each is read back through the staff API afterwards.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.models import Disruption
from disruptions.services import close_disruption, register_disruption, update_disruption
from network.models import Line, Stop
from network.services import deactivate_line, set_line_pattern_stops
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant
from schedules.services import (
    StopTimeSpec,
    VariantSpec,
    create_schedule,
    create_scheduled_trip,
    publish_schedule,
    revise_schedule,
)

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-103")]

SERVICE_DATE = date(2026, 12, 10)
STAFF = "/api/core/v1/staff"


def _client(role: str) -> APIClient:
    email = f"{role.lower()}-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    create_user_credentials(email=email, raw_password=password, full_name="Test User", role=role)
    login = APIClient().post("/api/core/v1/auth/login", {"email": email, "password": password}, format="json")
    assert login.status_code == 200
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.json()['accessToken']}")
    return client


def _published_schedule() -> tuple[Line, list[Stop], Schedule, ScheduledTrip]:
    line = Line.objects.create(code="L103", name="Line 103")
    stops = [Stop.objects.create(code=f"S103-{i}", name=f"Stop 103-{i}") for i in range(3)]
    pattern = set_line_pattern_stops(line, direction_label="Outbound", stop_ids=[s.id for s in stops])
    pattern_stop_ids = list(pattern.pattern_stops.order_by("position").values_list("id", flat=True))
    schedule = create_schedule(
        line=line,
        name="L103 Timetable",
        valid_from=SERVICE_DATE,
        valid_to=SERVICE_DATE + timedelta(days=30),
        variants=[
            VariantSpec(
                code="DAY",
                name="Service Day",
                condition_type=ScheduleVariant.ConditionType.WEEKLY.value,
                weekdays=list(range(1, 8)),
            )
        ],
    )
    trip = create_scheduled_trip(
        schedule,
        schedule.variants.get(code="DAY"),
        pattern=pattern,
        public_identifier="T103",
        start_time=time(8, 0),
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_id, arrival_offset_minutes=offset, departure_offset_minutes=offset)
            for ps_id, offset in zip(pattern_stop_ids, (0, 10, 20), strict=True)
        ],
    )
    return line, stops, publish_schedule(schedule), trip


def _items(body: Any) -> list[dict[str, Any]]:
    return body["results"] if isinstance(body, dict) else body


def test_superseded_schedule_revision_and_its_trips_remain_queryable() -> None:
    _, _, original, trip = _published_schedule()
    variant = original.variants.get(code="DAY")
    revision = revise_schedule(original)
    publish_schedule(revision, supersede_existing=True)
    client = _client(RoleAssignment.Role.STAFF)

    detail = client.get(f"{STAFF}/schedules/{original.id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == Schedule.Status.RETIRED
    assert body["retiredAt"] is not None and body["publishedAt"] is not None
    assert [v["code"] for v in body["variants"]] == ["DAY"]

    trips = client.get(f"{STAFF}/schedules/{original.id}/variants/{variant.id}/trips")
    assert trips.status_code == 200
    (old_trip,) = _items(trips.json())
    assert old_trip["id"] == str(trip.id)
    assert [st["arrivalOffsetMinutes"] for st in old_trip["stopTimes"]] == [0, 10, 20]

    current = client.get(f"{STAFF}/schedules/{revision.id}")
    assert current.json()["status"] == Schedule.Status.PUBLISHED


def test_closed_disruption_and_its_history_remain_queryable_after_the_line_is_deactivated() -> None:
    line, stops, _, _ = _published_schedule()
    actor = uuid.uuid4()
    start = datetime(2026, 12, 10, 7, 0, tzinfo=UTC)
    disruption = register_disruption(
        author_id=actor,
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Signal fault",
        delay_minutes=5,
        effective_from=start,
        effective_to=start + timedelta(hours=2),
        line_ids=[line.id],
    )
    update_disruption(disruption_id=disruption.id, actor_id=actor, delay_minutes=20, stop_ids=[stops[1].id])
    close_disruption(disruption_id=disruption.id, actor_id=actor)
    deactivate_line(line)
    client = _client(RoleAssignment.Role.STAFF)

    detail = client.get(f"{STAFF}/disruptions/{disruption.id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == Disruption.Status.CLOSED

    history = client.get(f"{STAFF}/disruptions/{disruption.id}/history")
    assert history.status_code == 200
    items = _items(history.json())
    assert [item["action"] for item in items] == ["REGISTERED", "UPDATED", "CLOSED"]
    first_scope, second_scope = items[0]["snapshot"]["scope"], items[1]["snapshot"]["scope"]
    assert first_scope["lineIds"] == [str(line.id)] and first_scope["stopIds"] == []
    assert second_scope["stopIds"] == [str(stops[1].id)]
    assert items[0]["snapshot"]["delayMinutes"] == 5

    line_detail = client.get(f"{STAFF}/lines/{line.id}")
    assert line_detail.status_code == 200
    assert line_detail.json()["status"] == Line.Status.INACTIVE


def test_history_reads_are_staff_only() -> None:
    line, _, original, _ = _published_schedule()
    disruption = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER.value,
        title="Closure",
        effective_from=datetime(2026, 12, 10, 7, 0, tzinfo=UTC),
        effective_to=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        line_ids=[line.id],
    )
    urls = (f"{STAFF}/schedules/{original.id}", f"{STAFF}/disruptions/{disruption.id}/history")
    anonymous, passenger = APIClient(), _client(RoleAssignment.Role.PASSENGER)
    for url in urls:
        assert anonymous.get(url).status_code == 401
        assert passenger.get(url).status_code == 403
