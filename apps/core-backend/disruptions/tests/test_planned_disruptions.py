import uuid
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.exceptions import InvalidDisruptionPeriodError
from disruptions.models import Disruption, DisruptionChange
from disruptions.selectors import disruption_matches_impact, resolve_disruption_status
from disruptions.services import register_disruption
from network.models import Line, Stop

LOGIN_URL = "/api/core/v1/auth/login"
STAFF_DISRUPTIONS_URL = "/api/core/v1/staff/disruptions"
PASSENGER_DISRUPTIONS_URL = "/api/core/v1/disruptions"


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current

    def set(self, current: datetime) -> None:
        self._current = current


def _login_staff() -> APIClient:
    email = f"staff-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    create_user_credentials(
        email=email,
        raw_password=password,
        full_name="Staff Planner",
        role=RoleAssignment.Role.STAFF,
    )
    client = APIClient()
    response = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert response.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return authed


@pytest.mark.django_db
@pytest.mark.req("FR-094")
def test_staff_plans_future_disruption_and_passenger_views_distinguish_and_apply_periods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    clock = _MutableClock(t0)
    monkeypatch.setattr("disruptions.api.views.default_clock", clock)

    staff = _login_staff()
    visitor = APIClient()
    line_active = Line.objects.create(code="L94A", name="Line 94A")
    line_planned = Line.objects.create(code="L94P", name="Line 94P")
    stop_planned = Stop.objects.create(code="S94P", name="Stop 94P")

    active_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Current traffic delay",
            "delayMinutes": 8,
            "scope": {"lineIds": [str(line_active.id)]},
        },
        format="json",
    )
    assert active_resp.status_code == 201
    active_id = active_resp.json()["id"]
    assert active_resp.json()["status"] == "ACTIVE"

    planned_start = t0 + timedelta(hours=2)
    planned_end = t0 + timedelta(hours=5)
    planned_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DIVERSION",
            "title": "Planned weekend works",
            "description": "Track resurfacing between 12:00 and 15:00",
            "effectiveFrom": planned_start.isoformat(),
            "effectiveTo": planned_end.isoformat(),
            "scope": {"lineIds": [str(line_planned.id)], "stopIds": [str(stop_planned.id)]},
        },
        format="json",
    )
    assert planned_resp.status_code == 201
    planned_body = planned_resp.json()
    planned_id = planned_body["id"]
    assert planned_body["status"] == "PLANNED"
    assert DisruptionChange.objects.get(disruption_id=planned_id).snapshot["status"] == "PLANNED"

    network_start = t0 + timedelta(hours=3)
    network_end = t0 + timedelta(hours=4)
    network_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "OTHER",
            "title": "Planned control upgrade",
            "effectiveFrom": network_start.isoformat(),
            "effectiveTo": network_end.isoformat(),
        },
        format="json",
    )
    assert network_resp.status_code == 201
    network_planned_id = network_resp.json()["id"]
    assert network_resp.json()["status"] == "PLANNED"

    # Before effectiveFrom (t0 = 10:00): passenger list shows both ACTIVE and PLANNED, clearly distinguished.
    all_visible = visitor.get(PASSENGER_DISRUPTIONS_URL)
    assert all_visible.status_code == 200
    statuses_by_id = {item["id"]: item["status"] for item in all_visible.json()["results"]}
    assert statuses_by_id == {
        active_id: "ACTIVE",
        planned_id: "PLANNED",
        network_planned_id: "PLANNED",
    }

    planned_only = visitor.get(PASSENGER_DISRUPTIONS_URL, {"status": "PLANNED"})
    assert {item["id"] for item in planned_only.json()["results"]} == {planned_id, network_planned_id}

    active_only = visitor.get(PASSENGER_DISRUPTIONS_URL, {"status": "ACTIVE"})
    assert [item["id"] for item in active_only.json()["results"]] == [active_id]

    assert visitor.get(PASSENGER_DISRUPTIONS_URL, {"status": "CLOSED"}).json()["results"] == []

    # Planned disruptions do not apply before effectiveFrom, and apply during [effectiveFrom, effectiveTo).
    at_now = visitor.get(PASSENGER_DISRUPTIONS_URL, {"lineId": str(line_planned.id), "at": t0.isoformat()})
    assert at_now.json()["results"] == []

    adjacent_before = visitor.get(
        PASSENGER_DISRUPTIONS_URL,
        {
            "lineId": str(line_planned.id),
            "periodFrom": (t0 + timedelta(hours=1)).isoformat(),
            "periodTo": planned_start.isoformat(),
        },
    )
    assert adjacent_before.json()["results"] == []

    at_planned_start = visitor.get(
        PASSENGER_DISRUPTIONS_URL,
        {"lineId": str(line_planned.id), "at": planned_start.isoformat()},
    )
    assert [(item["id"], item["status"]) for item in at_planned_start.json()["results"]] == [(planned_id, "PLANNED")]

    planned_obj = Disruption.objects.prefetch_related("scopes").get(id=planned_id)
    assert disruption_matches_impact(planned_obj, line_id=line_planned.id, clock=clock) is False
    assert disruption_matches_impact(planned_obj, line_id=line_planned.id, at=planned_start) is True
    assert disruption_matches_impact(planned_obj, line_id=line_planned.id, at=planned_end) is False

    # When clock reaches effectiveFrom (12:00), passenger views automatically see status ACTIVE without manual edit.
    clock.set(planned_start)
    detail_at_start = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{planned_id}")
    assert detail_at_start.status_code == 200
    assert detail_at_start.json()["status"] == "ACTIVE"

    active_at_start = visitor.get(PASSENGER_DISRUPTIONS_URL, {"status": "ACTIVE"})
    assert {item["id"] for item in active_at_start.json()["results"]} == {active_id, planned_id}

    planned_at_start = visitor.get(PASSENGER_DISRUPTIONS_URL, {"status": "PLANNED"})
    assert [item["id"] for item in planned_at_start.json()["results"]] == [network_planned_id]
    assert disruption_matches_impact(planned_obj, line_id=line_planned.id, clock=clock) is True

    # When clock reaches effectiveTo (15:00), passenger list hides ended disruption and detail/staff show CLOSED.
    clock.set(planned_end)
    after_end_list = visitor.get(PASSENGER_DISRUPTIONS_URL)
    assert [item["id"] for item in after_end_list.json()["results"]] == [active_id]

    detail_after_end = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{planned_id}")
    assert detail_after_end.status_code == 200
    assert detail_after_end.json()["status"] == "CLOSED"

    staff_closed = staff.get(STAFF_DISRUPTIONS_URL, {"status": "CLOSED"})
    assert {item["id"] for item in staff_closed.json()["results"]} == {planned_id, network_planned_id}
    assert disruption_matches_impact(planned_obj, line_id=line_planned.id, clock=clock) is False


@pytest.mark.django_db
@pytest.mark.req("FR-094")
def test_planned_disruption_lifecycle_transitions_and_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    t0 = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
    clock = _MutableClock(t0)
    monkeypatch.setattr("disruptions.api.views.default_clock", clock)

    staff = _login_staff()
    visitor = APIClient()
    line = Line.objects.create(code="L94L", name="Line 94L")

    cancelled_plan = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Cancelled future works",
        effective_from=t0 + timedelta(hours=4),
        effective_to=t0 + timedelta(hours=6),
        line_ids=[line.id],
        clock=clock,
    )
    assert resolve_disruption_status(cancelled_plan, clock=clock) == "PLANNED"

    closed_resp = staff.post(f"{STAFF_DISRUPTIONS_URL}/{cancelled_plan.id}/close", format="json")
    assert closed_resp.status_code == 200
    assert closed_resp.json()["status"] == "CLOSED"
    assert visitor.get(PASSENGER_DISRUPTIONS_URL, {"status": "PLANNED"}).json()["results"] == []
    at_cancelled_window = visitor.get(
        PASSENGER_DISRUPTIONS_URL,
        {"lineId": str(line.id), "at": (t0 + timedelta(hours=5)).isoformat()},
    )
    assert at_cancelled_window.json()["results"] == []

    bounded_future = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Planned bounded delay",
        delay_minutes=10,
        effective_from=t0 + timedelta(hours=2),
        effective_to=t0 + timedelta(hours=4),
        line_ids=[line.id],
        clock=clock,
    )
    assert resolve_disruption_status(bounded_future, clock=clock) == "PLANNED"

    open_future = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Planned open-ended notice",
        effective_from=t0 + timedelta(hours=2),
        line_ids=[line.id],
        clock=clock,
    )
    assert resolve_disruption_status(open_future, clock=clock) == "PLANNED"

    # Extending after effectiveFrom has passed syncs stored status and snapshot to ACTIVE.
    clock.set(t0 + timedelta(hours=3))
    assert resolve_disruption_status(open_future, clock=clock) == "ACTIVE"
    assert resolve_disruption_status(open_future, at=t0 + timedelta(days=30)) == "ACTIVE"

    extended = staff.post(
        f"{STAFF_DISRUPTIONS_URL}/{bounded_future.id}/extend",
        {"effectiveTo": (t0 + timedelta(hours=7)).isoformat()},
        format="json",
    )
    assert extended.status_code == 200
    assert extended.json()["status"] == "ACTIVE"
    latest_change = DisruptionChange.objects.filter(disruption=bounded_future).order_by("occurred_at", "id").last()
    assert latest_change is not None
    assert latest_change.snapshot["status"] == "ACTIVE"

    with pytest.raises(InvalidDisruptionPeriodError):
        resolve_disruption_status(bounded_future, at=datetime(2026, 12, 2, 9, 0))

    schema_resp = visitor.get("/api/core/v1/schema")
    assert schema_resp.status_code == 200
    schema = yaml.safe_load(schema_resp.content.decode("utf-8"))
    detail_op = schema["paths"][f"{PASSENGER_DISRUPTIONS_URL}/{{disruption_id}}"]["get"]
    ref = detail_op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    schema_name = ref.rsplit("/", 1)[-1]
    status_prop = schema["components"]["schemas"][schema_name]["properties"]["status"]
    assert status_prop["$ref"].endswith("/DisruptionStatusEnum")
