import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.db import transaction
from metro_common.correlation import reset_correlation_id, set_correlation_id
from metro_common.events import (
    DisruptionClosedV1,
    DisruptionCreatedV1,
    DisruptionUpdatedV1,
    EventEnvelope,
    ScheduleChangedV1,
    TripCancelledV1,
    TripDelayedV1,
    TripDivertedV1,
    TripRestoredV1,
    build_core_event_envelope,
)
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.models import Disruption
from disruptions.services import close_disruption, extend_disruption, register_disruption, update_disruption
from network.models import Line, PatternStop, RoutePattern, Stop
from outbox.models import OutboxEvent
from outbox.services import enqueue
from schedules.models import Schedule, ScheduledTrip, ScheduleVariant
from schedules.services import (
    StopTimeSpec,
    VariantSpec,
    create_schedule,
    create_scheduled_trip,
    publish_schedule,
    retire_schedule,
    revise_schedule,
)


class _FixedClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


def _seed_published_line(
    *,
    code_prefix: str = "64",
    trip_time: time = time(9, 0),
    late_trip_time: time = time(22, 0),
) -> tuple[Line, Stop, Stop, RoutePattern, Schedule, ScheduleVariant, ScheduledTrip, ScheduledTrip]:
    line = Line.objects.create(code=f"L{code_prefix}", name=f"Line {code_prefix}")
    stop_a = Stop.objects.create(code=f"S{code_prefix}A", name=f"Stop {code_prefix}A")
    stop_b = Stop.objects.create(code=f"S{code_prefix}B", name=f"Stop {code_prefix}B")
    pattern = RoutePattern.objects.create(line=line, direction_label="Outbound", revision=1)
    ps_a = PatternStop.objects.create(pattern=pattern, stop=stop_a, position=1)
    ps_b = PatternStop.objects.create(pattern=pattern, stop=stop_b, position=2)

    schedule = create_schedule(
        line=line,
        name="Weekday Timetable",
        valid_from=date(2026, 6, 1),
        valid_to=date(2026, 6, 30),
        variants=[
            VariantSpec(
                code="DAILY",
                name="All Days",
                condition_type=ScheduleVariant.ConditionType.WEEKLY,
                weekdays=[1, 2, 3, 4, 5, 6, 7],
            )
        ],
    )
    variant = schedule.variants.get()
    trip_morning = create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier=f"{code_prefix}-AM",
        start_time=trip_time,
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_a.id, arrival_offset_minutes=0, departure_offset_minutes=1),
            StopTimeSpec(pattern_stop_id=ps_b.id, arrival_offset_minutes=15, departure_offset_minutes=16),
        ],
    )
    trip_evening = create_scheduled_trip(
        schedule,
        variant,
        pattern=pattern,
        public_identifier=f"{code_prefix}-PM",
        start_time=late_trip_time,
        stop_times=[
            StopTimeSpec(pattern_stop_id=ps_a.id, arrival_offset_minutes=0, departure_offset_minutes=1),
            StopTimeSpec(pattern_stop_id=ps_b.id, arrival_offset_minutes=15, departure_offset_minutes=16),
        ],
    )
    return line, stop_a, stop_b, pattern, schedule, variant, trip_morning, trip_evening


@pytest.mark.django_db(transaction=True)
@pytest.mark.req("FR-064")
def test_outbox_enqueue_requires_atomic_transaction_and_rolls_back_on_failure() -> None:
    now = datetime(2026, 6, 10, 8, 0, tzinfo=UTC)
    payload = ScheduleChangedV1(
        entity_id="line-1",
        schedule_id=uuid.uuid4(),
        action="PUBLISHED",
        status="PUBLISHED",
        revision=1,
        version=1,
        title="Schedule published",
        line_id="line-1",
    )
    envelope = build_core_event_envelope(
        payload,
        event_key=f"test:{uuid.uuid4()}",
        occurred_at=now,
        correlation_id="corr-tx-check",
    )

    with pytest.raises(RuntimeError, match="transaction"):
        enqueue(envelope=envelope, routing_key=payload.ROUTING_KEY)

    with pytest.raises(ValueError, match="boom"):
        with transaction.atomic():
            enqueue(envelope=envelope, routing_key=payload.ROUTING_KEY)
            raise ValueError("boom")

    assert OutboxEvent.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.req("FR-064")
def test_schedule_publish_supersede_and_retire_emit_schedule_changed_with_affected_entities() -> None:
    line, stop_a, stop_b, pattern, rev1, _, trip_am, trip_pm = _seed_published_line(code_prefix="64S")
    OutboxEvent.objects.all().delete()

    clock = _FixedClock(datetime(2026, 6, 10, 8, 0, tzinfo=UTC))
    token = set_correlation_id("corr-sched-1")
    try:
        published = publish_schedule(rev1, clock=clock)
        events_after_publish = list(OutboxEvent.objects.order_by("created_at", "id"))
        assert len(events_after_publish) == 1
        pub_row = events_after_publish[0]
        assert pub_row.event_type == "ScheduleChanged"
        assert pub_row.routing_key == "core.schedule.changed"
        assert pub_row.status == OutboxEvent.Status.PENDING

        envelope = EventEnvelope.model_validate(pub_row.body)
        assert envelope.producer == "core-backend"
        assert envelope.correlation_id == "corr-sched-1"
        parsed = ScheduleChangedV1.model_validate(envelope.payload)
        assert parsed.action == "PUBLISHED"
        assert parsed.change_type == "SCHEDULE_CHANGE"
        assert parsed.line_id == str(line.id)
        assert set(parsed.stop_ids) == {str(stop_a.id), str(stop_b.id)}
        assert set(parsed.trip_ids) == {str(trip_am.id), str(trip_pm.id)}
        assert ("LINE", str(line.id)) in parsed.related_entities
        assert ("STOP", str(stop_a.id)) in parsed.related_entities
        assert ("TRIP", str(trip_am.id)) in parsed.related_entities

        # Retiring a DRAFT schedule does NOT affect passengers -> no ScheduleChanged emitted.
        draft = revise_schedule(published)
        before_draft_retire = OutboxEvent.objects.count()
        retire_schedule(draft, clock=clock)
        assert OutboxEvent.objects.count() == before_draft_retire

        # Publishing rev 2 superseding rev 1 emits SUPERSEDED for rev 1 and PUBLISHED for rev 2.
        rev2 = revise_schedule(published)
        OutboxEvent.objects.all().delete()
        publish_schedule(rev2, supersede_existing=True, clock=clock)
        sup_events = list(OutboxEvent.objects.order_by("created_at", "id"))
        actions = [ScheduleChangedV1.model_validate(e.body["payload"]).action for e in sup_events]
        assert actions == ["SUPERSEDED", "PUBLISHED"]

        # Retiring an active published schedule emits RETIRED.
        OutboxEvent.objects.all().delete()
        retire_schedule(rev2, clock=clock)
        ret_events = list(OutboxEvent.objects.all())
        assert len(ret_events) == 1
        assert ScheduleChangedV1.model_validate(ret_events[0].body["payload"]).action == "RETIRED"
    finally:
        reset_correlation_id(token)


@pytest.mark.django_db
@pytest.mark.req("FR-064")
def test_disruption_lifecycle_emits_created_updated_and_closed_and_trip_delay_cancel_diversion_events() -> None:
    line, stop_a, stop_b, _, schedule, _, trip_am, trip_pm = _seed_published_line(
        code_prefix="64D",
        trip_time=time(9, 0),
        late_trip_time=time(21, 0),
    )
    publish_schedule(schedule)
    OutboxEvent.objects.all().delete()

    staff_id = uuid.uuid4()
    # Service day 2026-06-10: morning trip runs 09:00-09:16 Lisbon (=08:00-08:16 UTC); PM runs 21:00 Lisbon (=20:00 UTC).
    window_start = datetime(2026, 6, 10, 7, 45, tzinfo=UTC)
    window_end = datetime(2026, 6, 10, 9, 0, tzinfo=UTC)
    clock = _FixedClock(datetime(2026, 6, 10, 7, 30, tzinfo=UTC))

    # 1. DELAY disruption on line intersecting morning trip only -> DisruptionCreated + TripDelayed
    delay = register_disruption(
        author_id=staff_id,
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Morning traffic congestion",
        description="Heavy delays on westbound arterial",
        delay_minutes=12,
        effective_from=window_start,
        effective_to=window_end,
        line_ids=[line.id],
        correlation_id="corr-dis-1",
        clock=clock,
    )
    created_rows = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert [row.event_type for row in created_rows] == ["DisruptionCreated", "TripDelayed"]
    assert created_rows[0].routing_key == "core.disruption.created"
    assert created_rows[1].routing_key == "core.trip.delayed"

    dis_created = DisruptionCreatedV1.model_validate(created_rows[0].body["payload"])
    assert dis_created.action == "CREATED"
    assert dis_created.change_type == "DISRUPTION"
    assert dis_created.line_id == str(line.id)
    assert set(dis_created.stop_ids) == {str(stop_a.id), str(stop_b.id)}
    assert dis_created.trip_ids == [str(trip_am.id)]
    assert ("TRIP", str(trip_am.id)) in dis_created.related_entities
    assert ("TRIP", str(trip_pm.id)) not in dis_created.related_entities

    trip_delayed = TripDelayedV1.model_validate(created_rows[1].body["payload"])
    assert trip_delayed.change_type == "DELAY"
    assert trip_delayed.operational_status == "DELAYED"
    assert trip_delayed.delay_minutes == 12
    assert trip_delayed.trip_id == trip_am.id
    assert trip_delayed.line_id == str(line.id)
    assert set(trip_delayed.stop_ids) == {str(stop_a.id), str(stop_b.id)}

    # 2. Update/extend disruption: change to DIVERSION and extend -> DisruptionUpdated + TripDiverted
    OutboxEvent.objects.all().delete()
    update_disruption(
        disruption_id=delay.id,
        actor_id=staff_id,
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Detour via bridge",
        correlation_id="corr-dis-2",
        clock=clock,
    )
    updated_rows = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert [row.event_type for row in updated_rows] == ["DisruptionUpdated", "TripDiverted"]
    dis_updated = DisruptionUpdatedV1.model_validate(updated_rows[0].body["payload"])
    assert dis_updated.action == "UPDATED"
    assert updated_rows[0].routing_key == "core.disruption.updated"
    trip_diverted = TripDivertedV1.model_validate(updated_rows[1].body["payload"])
    assert trip_diverted.operational_status == "DIVERTED"
    assert updated_rows[1].routing_key == "core.trip.diverted"

    # Extend window to stay open slightly longer -> emits DisruptionUpdated + TripDiverted
    OutboxEvent.objects.all().delete()
    extend_disruption(
        disruption_id=delay.id,
        actor_id=staff_id,
        effective_to=window_end + timedelta(minutes=30),
        correlation_id="corr-dis-ext",
        clock=clock,
    )
    ext_rows = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert [row.event_type for row in ext_rows] == ["DisruptionUpdated", "TripDiverted"]

    # 3. Close disruption -> DisruptionClosed + TripRestored
    OutboxEvent.objects.all().delete()
    close_disruption(disruption_id=delay.id, actor_id=staff_id, correlation_id="corr-dis-3", clock=clock)
    closed_rows = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert [row.event_type for row in closed_rows] == ["DisruptionClosed", "TripRestored"]
    assert closed_rows[0].routing_key == "core.disruption.closed"
    assert closed_rows[1].routing_key == "core.trip.restored"
    dis_closed = DisruptionClosedV1.model_validate(closed_rows[0].body["payload"])
    assert dis_closed.action == "CLOSED"
    assert dis_closed.status == "CLOSED"
    trip_restored = TripRestoredV1.model_validate(closed_rows[1].body["payload"])
    assert trip_restored.operational_status == "ON_TIME"

    # 4. Explicit CANCELLATION targeting trip_pm directly -> DisruptionCreated + TripCancelled
    OutboxEvent.objects.all().delete()
    register_disruption(
        author_id=staff_id,
        disruption_type=Disruption.DisruptionType.CANCELLATION,
        title="Vehicle mechanical breakdown",
        effective_from=window_start,
        effective_to=datetime(2026, 6, 10, 22, 0, tzinfo=UTC),
        trip_ids=[trip_pm.id],
        correlation_id="corr-dis-4",
        clock=clock,
    )
    cancel_rows = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert [row.event_type for row in cancel_rows] == ["DisruptionCreated", "TripCancelled"]
    assert cancel_rows[1].routing_key == "core.trip.cancelled"
    trip_cancelled = TripCancelledV1.model_validate(cancel_rows[1].body["payload"])
    assert trip_cancelled.trip_id == trip_pm.id
    assert trip_cancelled.operational_status == "CANCELLED"
    assert trip_cancelled.line_id == str(line.id)
    assert set(trip_cancelled.stop_ids) == {str(stop_a.id), str(stop_b.id)}


@pytest.mark.django_db
@pytest.mark.req("FR-064")
def test_staff_http_endpoints_emit_correlated_outbox_events() -> None:
    staff_email = f"staff-{uuid.uuid4().hex[:8]}@example.com"
    create_user_credentials(
        email=staff_email,
        raw_password="secret-password-123",
        full_name="Staff User",
        role=RoleAssignment.Role.STAFF,
    )
    client = APIClient()
    login_resp = client.post(
        "/api/core/v1/auth/login", {"email": staff_email, "password": "secret-password-123"}, format="json"
    )
    assert login_resp.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_resp.json()['accessToken']}")

    line, stop_a, stop_b, _, schedule, _, trip_am, _ = _seed_published_line(code_prefix="64H")
    OutboxEvent.objects.all().delete()

    # Publish schedule over HTTP with X-Correlation-Id
    pub_resp = client.post(
        f"/api/core/v1/staff/schedules/{schedule.id}/publish",
        {},
        format="json",
        HTTP_X_CORRELATION_ID="corr-http-sched",
    )
    assert pub_resp.status_code == 200
    sched_event = OutboxEvent.objects.get()
    assert sched_event.event_type == "ScheduleChanged"
    assert sched_event.body["correlationId"] == "corr-http-sched"
    assert str(trip_am.id) in sched_event.body["payload"]["tripIds"]
    assert {str(stop_a.id), str(stop_b.id)} == set(sched_event.body["payload"]["stopIds"])

    # Register disruption affecting stop_a over HTTP -> DisruptionCreated + TripDiverted
    OutboxEvent.objects.all().delete()
    dis_resp = client.post(
        "/api/core/v1/staff/disruptions",
        {
            "type": "DIVERSION",
            "title": "Roadworks detour",
            "effectiveFrom": "2026-06-10T07:00:00Z",
            "effectiveTo": "2026-06-10T10:00:00Z",
            "scope": {"lineIds": [], "stopIds": [str(stop_a.id)], "tripIds": []},
        },
        format="json",
        HTTP_X_CORRELATION_ID="corr-http-dis",
    )
    assert dis_resp.status_code == 201
    dis_events = list(OutboxEvent.objects.order_by("created_at", "id"))
    assert [row.event_type for row in dis_events] == ["DisruptionCreated", "TripDiverted"]
    assert all(row.body["correlationId"] == "corr-http-dis" for row in dis_events)
    assert str(line.id) in {eid for _, eid in dis_events[0].body["payload"]["relatedEntities"]}
