"""End-to-end FR-093 disruption propagation trace tests in core-backend."""

import json
import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from accounts.services import create_user_credentials
from disruptions.models import Disruption
from network.models import Line, PatternStop, RoutePattern, Stop
from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE, OutboxPublisher
from schedules.services import StopTimeSpec, VariantSpec, create_schedule, create_scheduled_trip, publish_schedule


class _RecordingAmqpChannel:
    """In-memory topic exchange capture verifying published AMQP routing keys and envelopes."""

    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []
        self.is_closed = False

    def exchange_declare(self, *, exchange: str, exchange_type: str, durable: bool) -> None:
        assert exchange == DEFAULT_EXCHANGE
        assert exchange_type == "topic"
        assert durable is True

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
        assert mandatory is True
        self.published.append(
            {
                "exchange": exchange,
                "routing_key": routing_key,
                "envelope": json.loads(body.decode("utf-8")),
                "correlation_id": properties.correlation_id,
                "message_id": properties.message_id,
            }
        )
        return True

    def close(self) -> None:
        self.is_closed = True


def _staff_client() -> APIClient:
    email = f"staff-fr093-{uuid.uuid4().hex[:8]}@example.com"
    create_user_credentials(
        email=email,
        raw_password="secret-password-123",
        full_name="FR093 Staff",
        role="staff",
    )
    client = APIClient()
    login_resp = client.post(
        "/api/core/v1/auth/login", {"email": email, "password": "secret-password-123"}, format="json"
    )
    assert login_resp.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['accessToken']}")
    return client


def _seed_two_lines(
    service_date: Any,
) -> tuple[Line, Line, Stop, Stop, Stop, Any, Any]:
    line_1 = Line.objects.create(code="L93A", name="Line 93 Affected")
    line_2 = Line.objects.create(code="L93B", name="Line 93 Control")
    stop_a = Stop.objects.create(code="S93A", name="Origin Stop")
    stop_b = Stop.objects.create(code="S93B", name="Terminus Stop")
    stop_c = Stop.objects.create(code="S93C", name="Unrelated Stop")

    pat_1 = RoutePattern.objects.create(line=line_1, direction_label="Outbound", revision=1)
    ps_1a = PatternStop.objects.create(pattern=pat_1, stop=stop_a, position=1)
    ps_1b = PatternStop.objects.create(pattern=pat_1, stop=stop_b, position=2)

    pat_2 = RoutePattern.objects.create(line=line_2, direction_label="Outbound", revision=1)
    ps_2c = PatternStop.objects.create(pattern=pat_2, stop=stop_c, position=1)

    variant_spec = [
        VariantSpec(
            code="DAILY",
            name="All Days",
            condition_type="WEEKLY",
            weekdays=[1, 2, 3, 4, 5, 6, 7],
        )
    ]
    sched_1 = create_schedule(
        line=line_1,
        name="Affected Timetable",
        valid_from=service_date - timedelta(days=1),
        valid_to=service_date + timedelta(days=3),
        variants=variant_spec,
    )
    var_1 = sched_1.variants.get()
    trip_1 = create_scheduled_trip(
        sched_1,
        var_1,
        pattern=pat_1,
        public_identifier="L93A-1200",
        start_time=time(12, 0),
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_1a.id, arrival_offset_minutes=0, departure_offset_minutes=1),
            StopTimeSpec(pattern_stop_id=ps_1b.id, arrival_offset_minutes=15, departure_offset_minutes=16),
        ],
    )
    publish_schedule(sched_1)

    sched_2 = create_schedule(
        line=line_2,
        name="Control Timetable",
        valid_from=service_date - timedelta(days=1),
        valid_to=service_date + timedelta(days=3),
        variants=variant_spec,
    )
    var_2 = sched_2.variants.get()
    trip_2 = create_scheduled_trip(
        sched_2,
        var_2,
        pattern=pat_2,
        public_identifier="L93B-1200",
        start_time=time(12, 0),
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_2c.id, arrival_offset_minutes=0, departure_offset_minutes=1),
        ],
    )
    publish_schedule(sched_2)

    return line_1, line_2, stop_a, stop_b, stop_c, trip_1, trip_2


@pytest.mark.django_db
@pytest.mark.req("FR-093")
def test_staff_disruption_create_update_extend_close_propagates_to_views_and_events() -> None:
    """Trace create, update, extend, and close across FR-010..FR-013 views and published events."""
    local_tz = ZoneInfo(settings.OPERATING_TIMEZONE)
    now_local = datetime.now(UTC).astimezone(local_tz)
    service_date = now_local.date()
    day_start_utc = datetime.combine(service_date, time(0, 0), tzinfo=local_tz).astimezone(UTC)
    initial_end_utc = day_start_utc + timedelta(hours=26)
    extended_end_utc = initial_end_utc + timedelta(hours=3)

    line_1, line_2, stop_a, _stop_b, stop_c, trip_1, trip_2 = _seed_two_lines(service_date)
    OutboxEvent.objects.all().delete()

    staff_client = _staff_client()
    public_client = APIClient()
    amqp_channel = _RecordingAmqpChannel()
    publisher = OutboxPublisher(channel=amqp_channel)

    # --- 1. CREATE DISRUPTION (+10 min delay on line_1) ---
    create_resp = staff_client.post(
        "/api/core/v1/staff/disruptions",
        {
            "type": "DELAY",
            "title": "Signal fault on Line 93A",
            "description": "Minor delays due to signal check",
            "delayMinutes": 10,
            "effectiveFrom": day_start_utc.isoformat(),
            "effectiveTo": initial_end_utc.isoformat(),
            "scope": {"lineIds": [str(line_1.id)], "stopIds": [], "tripIds": []},
        },
        format="json",
        HTTP_X_CORRELATION_ID="corr-fr093-create",
    )
    assert create_resp.status_code == 201
    disruption_id = create_resp.json()["id"]

    lines_resp = public_client.get("/api/core/v1/lines")
    assert lines_resp.status_code == 200
    lines_by_id = {item["id"]: item for item in lines_resp.json()["results"]}
    assert [d["id"] for d in lines_by_id[str(line_1.id)]["disruptions"]] == [disruption_id]
    assert lines_by_id[str(line_1.id)]["disruptions"][0]["delayMinutes"] == 10
    assert lines_by_id[str(line_2.id)]["disruptions"] == []

    line_stops_resp = public_client.get(f"/api/core/v1/lines/{line_1.id}/stops")
    assert line_stops_resp.status_code == 200
    assert [d["id"] for d in line_stops_resp.json()["disruptions"]] == [disruption_id]

    active_feed = public_client.get("/api/core/v1/disruptions").json()["results"]
    assert [d["id"] for d in active_feed] == [disruption_id]

    sched_resp = public_client.get(
        f"/api/core/v1/lines/{line_1.id}/schedule", {"serviceDate": service_date.isoformat()}
    )
    assert sched_resp.status_code == 200
    sched_data = sched_resp.json()
    assert [d["id"] for d in sched_data["disruptions"]] == [disruption_id]
    assert sched_data["trips"][0]["id"] == str(trip_1.id)
    assert sched_data["trips"][0]["operationalStatus"] == "DELAYED"
    assert sched_data["trips"][0]["delayMinutes"] == 10
    assert sched_data["trips"][0]["stopTimes"][0]["departureTime"] == "12:01:00"
    assert sched_data["trips"][0]["stopTimes"][0]["expectedDepartureTime"] == "12:11:00"

    dep_resp = public_client.get(
        f"/api/core/v1/stops/{stop_a.id}/departures", {"serviceDate": service_date.isoformat()}
    )
    assert dep_resp.status_code == 200
    assert dep_resp.json()["departures"][0]["operationalStatus"] == "DELAYED"
    assert dep_resp.json()["departures"][0]["delayMinutes"] == 10
    assert dep_resp.json()["departures"][0]["expectedDepartureTime"] == "12:11:00"

    ctrl_sched = public_client.get(
        f"/api/core/v1/lines/{line_2.id}/schedule", {"serviceDate": service_date.isoformat()}
    )
    assert ctrl_sched.json()["trips"][0]["id"] == str(trip_2.id)
    assert ctrl_sched.json()["trips"][0]["operationalStatus"] == "ON_TIME"

    pub_1 = publisher.publish_pending(batch_size=20)
    assert pub_1.published == 2
    assert [(m["routing_key"], m["envelope"]["type"], m["correlation_id"]) for m in amqp_channel.published] == [
        ("core.disruption.created", "DisruptionCreated", "corr-fr093-create"),
        ("core.trip.delayed", "TripDelayed", "corr-fr093-create"),
    ]

    # --- 2. UPDATE & EXTEND DISRUPTION (+25 min delay, extended window) ---
    update_resp = staff_client.patch(
        f"/api/core/v1/staff/disruptions/{disruption_id}",
        {"title": "Severe signal fault on Line 93A", "delayMinutes": 25},
        format="json",
        HTTP_X_CORRELATION_ID="corr-fr093-update",
    )
    assert update_resp.status_code == 200
    assert update_resp.json()["version"] == 2

    extend_resp = staff_client.post(
        f"/api/core/v1/staff/disruptions/{disruption_id}/extend",
        {"effectiveTo": extended_end_utc.isoformat()},
        format="json",
        HTTP_X_CORRELATION_ID="corr-fr093-extend",
    )
    assert extend_resp.status_code == 200
    assert extend_resp.json()["version"] == 3

    updated_sched = public_client.get(
        f"/api/core/v1/lines/{line_1.id}/schedule",
        {"serviceDate": service_date.isoformat()},
    ).json()
    assert updated_sched["disruptions"][0]["title"] == "Severe signal fault on Line 93A"
    assert updated_sched["disruptions"][0]["delayMinutes"] == 25
    assert updated_sched["trips"][0]["delayMinutes"] == 25
    assert updated_sched["trips"][0]["stopTimes"][0]["expectedDepartureTime"] == "12:26:00"

    updated_dep = public_client.get(
        f"/api/core/v1/stops/{stop_a.id}/departures",
        {"serviceDate": service_date.isoformat()},
    ).json()
    assert updated_dep["departures"][0]["expectedDepartureTime"] == "12:26:00"
    assert updated_dep["departures"][0]["disruptions"][0]["title"] == "Severe signal fault on Line 93A"

    # Control stop remains untouched across updates
    ctrl_dep = public_client.get(
        f"/api/core/v1/stops/{stop_c.id}/departures",
        {"serviceDate": service_date.isoformat()},
    ).json()
    assert ctrl_dep["departures"][0]["operationalStatus"] == "ON_TIME"

    pub_2 = publisher.publish_pending(batch_size=20)
    assert pub_2.published == 4
    second_batch = amqp_channel.published[2:]
    assert [(m["routing_key"], m["envelope"]["type"], m["correlation_id"]) for m in second_batch] == [
        ("core.disruption.updated", "DisruptionUpdated", "corr-fr093-update"),
        ("core.trip.delayed", "TripDelayed", "corr-fr093-update"),
        ("core.disruption.updated", "DisruptionUpdated", "corr-fr093-extend"),
        ("core.trip.delayed", "TripDelayed", "corr-fr093-extend"),
    ]

    # --- 3. CLOSE DISRUPTION (restores passenger views and triggers closure events) ---
    close_resp = staff_client.post(
        f"/api/core/v1/staff/disruptions/{disruption_id}/close",
        {},
        format="json",
        HTTP_X_CORRELATION_ID="corr-fr093-close",
    )
    assert close_resp.status_code == 200
    assert close_resp.json()["status"] == Disruption.Status.CLOSED
    assert close_resp.json()["version"] == 4

    lines_after = {item["id"]: item for item in public_client.get("/api/core/v1/lines").json()["results"]}
    assert lines_after[str(line_1.id)]["disruptions"] == []
    assert public_client.get(f"/api/core/v1/lines/{line_1.id}/stops").json()["disruptions"] == []
    assert public_client.get("/api/core/v1/disruptions").json()["results"] == []
    assert public_client.get(f"/api/core/v1/disruptions/{disruption_id}").json()["status"] == "CLOSED"

    sched_after = public_client.get(
        f"/api/core/v1/lines/{line_1.id}/schedule",
        {"serviceDate": service_date.isoformat()},
    ).json()
    assert sched_after["disruptions"] == []
    assert sched_after["trips"][0]["operationalStatus"] == "ON_TIME"
    assert sched_after["trips"][0]["delayMinutes"] is None
    assert sched_after["trips"][0]["disruptions"] == []
    assert sched_after["trips"][0]["stopTimes"][0]["expectedDepartureTime"] == "12:01:00"

    dep_after = public_client.get(
        f"/api/core/v1/stops/{stop_a.id}/departures",
        {"serviceDate": service_date.isoformat()},
    ).json()
    assert dep_after["departures"][0]["operationalStatus"] == "ON_TIME"
    assert dep_after["departures"][0]["expectedDepartureTime"] == "12:01:00"

    pub_3 = publisher.publish_pending(batch_size=20)
    assert pub_3.published == 2
    third_batch = amqp_channel.published[6:]
    assert [(m["routing_key"], m["envelope"]["type"], m["correlation_id"]) for m in third_batch] == [
        ("core.disruption.closed", "DisruptionClosed", "corr-fr093-close"),
        ("core.trip.restored", "TripRestored", "corr-fr093-close"),
    ]
    assert OutboxEvent.objects.filter(status=OutboxEvent.Status.PENDING).count() == 0
