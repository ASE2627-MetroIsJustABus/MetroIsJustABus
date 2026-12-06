"""Tests for FR-069 staff changes emitting outbox events and relaying to AMQP."""

import json
import uuid
from datetime import date, time
from typing import Any

import pytest
from metro_common.events import EventEnvelope, NetworkChangedV1, ScheduleChangedV1
from rest_framework.test import APIClient

from accounts.services import create_user_credentials
from network.models import Line, PatternStop, RoutePattern, Stop
from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE, OutboxPublisher
from schedules.models import Schedule, ScheduledTrip
from schedules.services import (
    StopTimeSpec,
    VariantSpec,
    create_schedule,
    create_scheduled_trip,
    publish_schedule,
    revise_schedule,
)


class _ConfirmTopicChannel:
    """In-memory RabbitMQ confirm channel capturing published FR-069 envelopes."""

    def __init__(self) -> None:
        self.is_closed = False
        self.published: list[dict[str, Any]] = []  # Any: captured AMQP publish kwargs

    def exchange_declare(self, *, exchange: str, exchange_type: str, durable: bool) -> None:
        pass

    def confirm_delivery(self) -> None:
        pass

    def add_on_return_callback(self, callback: Any) -> None:
        pass

    def basic_publish(
        self,
        *,
        exchange: str,
        routing_key: str,
        body: bytes,
        properties: Any,
        mandatory: bool,
    ) -> bool:
        self.published.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "body": json.loads(body.decode("utf-8")),
                "correlation_id": properties.correlation_id,
                "mandatory": mandatory,
            }
        )
        return True

    def close(self) -> None:
        self.is_closed = True


def _staff_client() -> APIClient:
    email = f"staff-69-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    create_user_credentials(
        email=email,
        raw_password=password,
        full_name="Staff FR069",
        role="staff",
    )
    client = APIClient()
    login_resp = client.post("/api/core/v1/auth/login", {"email": email, "password": password}, format="json")
    assert login_resp.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['accessToken']}")
    return client


def _seed_published_network_and_schedule(
    *,
    prefix: str,
    condition_type: str = "WEEKLY",
) -> tuple[Line, Stop, Stop, Stop, Schedule, ScheduledTrip]:
    line = Line.objects.create(code=f"L{prefix}", name=f"Line {prefix}")
    stop_a = Stop.objects.create(code=f"S{prefix}A", name=f"Stop {prefix}A")
    stop_b = Stop.objects.create(code=f"S{prefix}B", name=f"Stop {prefix}B")
    stop_c = Stop.objects.create(code=f"S{prefix}C", name=f"Stop {prefix}C")
    pattern = RoutePattern.objects.create(line=line, direction_label="Outbound", revision=1)
    ps_a = PatternStop.objects.create(pattern=pattern, stop=stop_a, position=1)
    ps_b = PatternStop.objects.create(pattern=pattern, stop=stop_b, position=2)

    variant_spec = (
        VariantSpec(
            code="HOL",
            name="Public Holidays",
            condition_type="HOLIDAY",
        )
        if condition_type == "HOLIDAY"
        else VariantSpec(
            code="DAILY",
            name="All Days",
            condition_type="WEEKLY",
            weekdays=[1, 2, 3, 4, 5, 6, 7],
        )
    )
    schedule = create_schedule(
        line=line,
        name=f"Schedule {prefix}",
        valid_from=date(2026, 6, 1),
        valid_to=date(2026, 6, 30),
        variants=[variant_spec],
    )
    variant = schedule.variants.get()
    trip = create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier=f"{prefix}-100",
        start_time=time(9, 0),
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_a.id, arrival_offset_minutes=0, departure_offset_minutes=1),
            StopTimeSpec(pattern_stop_id=ps_b.id, arrival_offset_minutes=12, departure_offset_minutes=13),
        ],
    )
    published = publish_schedule(schedule)
    return line, stop_a, stop_b, stop_c, published, trip


@pytest.mark.django_db
@pytest.mark.req("FR-069")
def test_staff_http_edits_affecting_passenger_info_emit_and_publish_events() -> None:
    """Verify real staff API network, schedule, and disruption edits emit and relay AMQP events."""
    client = _staff_client()
    line, stop_a, stop_b, stop_c, published, trip = _seed_published_network_and_schedule(prefix="69E")
    OutboxEvent.objects.all().delete()

    # 1. Edit active stop name via staff API
    stop_resp = client.patch(
        f"/api/core/v1/staff/stops/{stop_a.id}",
        {"name": "Central Terminal"},
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-stop",
    )
    assert stop_resp.status_code == 200
    stop_row = OutboxEvent.objects.get()
    assert stop_row.event_type == "NetworkChanged"
    assert stop_row.routing_key == "core.network.changed"
    stop_payload = NetworkChangedV1.model_validate(stop_row.body["payload"])
    assert stop_payload.entity_type == "STOP"
    assert stop_payload.action == "UPDATED"
    assert stop_payload.change_type == "SCHEDULE_CHANGE"
    assert ("STOP", str(stop_a.id)) in stop_payload.related_entities
    assert ("LINE", str(line.id)) in stop_payload.related_entities
    assert ("TRIP", str(trip.id)) in stop_payload.related_entities

    # 2. Revise & publish a new schedule via staff API (before retiring pattern rev 1)
    draft = revise_schedule(published)
    pub_resp = client.post(
        f"/api/core/v1/staff/schedules/{draft.id}/publish",
        {"supersedeExisting": True},
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-sched",
    )
    assert pub_resp.status_code == 200

    # 3. Update published line stop sequence (replacing stop_b with stop_c) via staff API
    pattern_resp = client.put(
        f"/api/core/v1/staff/lines/{line.id}/patterns",
        {"directionLabel": "Outbound", "stopIds": [str(stop_a.id), str(stop_c.id)]},
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-pattern",
    )
    assert pattern_resp.status_code == 200
    pattern_row = OutboxEvent.objects.order_by("created_at", "id").last()
    assert pattern_row is not None
    pattern_payload = NetworkChangedV1.model_validate(pattern_row.body["payload"])
    assert pattern_payload.entity_type == "LINE"
    assert pattern_payload.action == "PATTERN_UPDATED"
    assert {str(stop_a.id), str(stop_b.id), str(stop_c.id)}.issubset(set(pattern_payload.stop_ids))

    # 4. Edit active line name via staff API
    line_resp = client.patch(
        f"/api/core/v1/staff/lines/{line.id}",
        {"name": "Metro Express"},
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-line",
    )
    assert line_resp.status_code == 200
    line_row = OutboxEvent.objects.order_by("created_at", "id").last()
    assert line_row is not None
    assert NetworkChangedV1.model_validate(line_row.body["payload"]).action == "UPDATED"

    # 5. Register disruption via staff API
    dis_resp = client.post(
        "/api/core/v1/staff/disruptions",
        {
            "type": "DELAY",
            "title": "Bridge maintenance",
            "delayMinutes": 8,
            "effectiveFrom": "2026-06-10T07:30:00Z",
            "effectiveTo": "2026-06-10T10:30:00Z",
            "scope": {"lineIds": [str(line.id)], "stopIds": [], "tripIds": []},
        },
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-dis",
    )
    assert dis_resp.status_code == 201

    # 6. Deactivate active line and active stop via staff API
    deact_line_resp = client.post(
        f"/api/core/v1/staff/lines/{line.id}/deactivate",
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-line-deact",
    )
    assert deact_line_resp.status_code == 200
    deact_stop_resp = client.post(
        f"/api/core/v1/staff/stops/{stop_a.id}/deactivate",
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-stop-deact",
    )
    assert deact_stop_resp.status_code == 200

    # Relay all pending outbox events through OutboxPublisher
    channel = _ConfirmTopicChannel()
    publisher = OutboxPublisher(channel=channel)
    result = publisher.publish_pending(batch_size=20)
    assert result.failed == 0
    assert result.published == 9
    assert OutboxEvent.objects.filter(status=OutboxEvent.Status.PENDING).count() == 0

    published_types = [msg["body"]["type"] for msg in channel.published]
    assert published_types == [
        "NetworkChanged",
        "ScheduleChanged",
        "ScheduleChanged",
        "NetworkChanged",
        "NetworkChanged",
        "DisruptionCreated",
        "TripDelayed",
        "NetworkChanged",
        "NetworkChanged",
    ]
    assert all(msg["exchange"] == DEFAULT_EXCHANGE and msg["mandatory"] for msg in channel.published)
    assert all(EventEnvelope.model_validate(msg["body"]).producer == "core-backend" for msg in channel.published)
    assert channel.published[0]["correlation_id"] == "corr-69-stop"


@pytest.mark.django_db
@pytest.mark.req("FR-069")
def test_holiday_edits_affecting_published_holiday_variant_emit_schedule_changed() -> None:
    """Verify staff holiday mutations notify only published schedules with active HOLIDAY variants."""
    client = _staff_client()
    holiday_line, _, _, _, holiday_sched, _ = _seed_published_network_and_schedule(
        prefix="69H",
        condition_type="HOLIDAY",
    )
    _weekly_line, _, _, _, _weekly_sched, _ = _seed_published_network_and_schedule(
        prefix="69W",
        condition_type="WEEKLY",
    )
    OutboxEvent.objects.all().delete()

    create_resp = client.post(
        "/api/core/v1/staff/holidays",
        {"serviceDate": "2026-06-10", "name": "City Day"},
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-hol-1",
    )
    assert create_resp.status_code == 201
    holiday_id = create_resp.json()["id"]

    patch_resp = client.patch(
        f"/api/core/v1/staff/holidays/{holiday_id}",
        {"name": "Municipal Holiday"},
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-hol-2",
    )
    assert patch_resp.status_code == 200

    deact_resp = client.post(
        f"/api/core/v1/staff/holidays/{holiday_id}/deactivate",
        format="json",
        HTTP_X_CORRELATION_ID="corr-69-hol-3",
    )
    assert deact_resp.status_code == 200

    rows = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert len(rows) == 3
    for row in rows:
        assert row.event_type == "ScheduleChanged"
        parsed = ScheduleChangedV1.model_validate(row.body["payload"])
        assert parsed.action == "HOLIDAY_UPDATED"
        assert parsed.schedule_id == holiday_sched.id
        assert parsed.line_id == str(holiday_line.id)


@pytest.mark.django_db
@pytest.mark.req("FR-069")
def test_non_passenger_facing_edits_do_not_emit_events() -> None:
    """Verify draft schedule edits, no-op updates, and already-inactive edits stay silent."""
    client = _staff_client()
    line, stop_a, _, _, published, _ = _seed_published_network_and_schedule(prefix="69N")
    OutboxEvent.objects.all().delete()

    # Draft schedule creation and update do not affect passengers
    draft = revise_schedule(published)
    assert (
        client.patch(f"/api/core/v1/staff/schedules/{draft.id}", {"name": "Draft Rename"}, format="json").status_code
        == 200
    )
    assert client.post(f"/api/core/v1/staff/schedules/{draft.id}/retire", format="json").status_code == 200
    assert OutboxEvent.objects.count() == 0

    # No-op stop/line PATCH does not emit
    assert (
        client.patch(f"/api/core/v1/staff/stops/{stop_a.id}", {"name": stop_a.name}, format="json").status_code == 200
    )
    assert client.patch(f"/api/core/v1/staff/lines/{line.id}", {"name": line.name}, format="json").status_code == 200
    assert OutboxEvent.objects.count() == 0

    # Deactivate once -> 1 event; editing or deactivating again while INACTIVE -> 0 additional events
    assert client.post(f"/api/core/v1/staff/stops/{stop_a.id}/deactivate", format="json").status_code == 200
    assert OutboxEvent.objects.count() == 1
    assert (
        client.patch(f"/api/core/v1/staff/stops/{stop_a.id}", {"name": "Inactive Rename"}, format="json").status_code
        == 200
    )
    assert client.post(f"/api/core/v1/staff/stops/{stop_a.id}/deactivate", format="json").status_code == 200
    assert OutboxEvent.objects.count() == 1
