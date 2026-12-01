import uuid
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.models import Disruption, DisruptionChange
from disruptions.services import register_disruption
from network.models import Line, Stop

LOGIN_URL = "/api/core/v1/auth/login"
STAFF_DISRUPTIONS_URL = "/api/core/v1/staff/disruptions"
PASSENGER_DISRUPTIONS_URL = "/api/core/v1/disruptions"


class _FixedClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


def _login_as(role: str) -> tuple[APIClient, str]:
    email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    user = create_user_credentials(
        email=email,
        password=password,
        full_name=f"{role.title()} User",
        contact_email=email,
        role=role,
    )
    client = APIClient()
    response = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert response.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return authed, str(user.id)


@pytest.mark.django_db
@pytest.mark.req("FR-090")
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-050")
def test_staff_disruption_endpoints_reject_visitor_and_passenger() -> None:
    line = Line.objects.create(code="L1", name="Line 1")
    disruption = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Signal delay",
        delay_minutes=10,
        line_ids=[line.id],
    )
    payload = {
        "type": "DELAY",
        "title": "Blocked write",
        "delayMinutes": 5,
        "scope": {"lineIds": [str(line.id)]},
    }

    visitor = APIClient()
    assert visitor.get(STAFF_DISRUPTIONS_URL).status_code == 401
    assert visitor.get(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}").status_code == 401
    assert visitor.post(STAFF_DISRUPTIONS_URL, payload, format="json").status_code == 401

    passenger, _ = _login_as(RoleAssignment.Role.PASSENGER)
    assert passenger.get(STAFF_DISRUPTIONS_URL).status_code == 403
    assert passenger.get(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}").status_code == 403
    assert passenger.post(STAFF_DISRUPTIONS_URL, payload, format="json").status_code == 403


@pytest.mark.django_db
@pytest.mark.req("FR-090")
def test_staff_registers_all_disruption_types_and_passengers_can_query_them() -> None:
    staff, staff_id = _login_as(RoleAssignment.Role.STAFF)
    passenger, _ = _login_as(RoleAssignment.Role.PASSENGER)
    visitor = APIClient()

    line_a = Line.objects.create(code="LA", name="Line A")
    line_b = Line.objects.create(code="LB", name="Line B")
    stop_1 = Stop.objects.create(code="S1", name="Central")
    stop_2 = Stop.objects.create(code="S2", name="Terminal")
    trip_id = uuid.uuid4()

    now = datetime.now(UTC)
    future_start = (now + timedelta(hours=4)).isoformat().replace("+00:00", "Z")
    future_end = (now + timedelta(hours=8)).isoformat().replace("+00:00", "Z")

    requests_by_type = [
        (
            "DELAY",
            {
                "type": "DELAY",
                "title": "Minor signal delay",
                "description": "15 minute delay between Central and Terminal.",
                "delayMinutes": 15,
                "scope": {"lineIds": [str(line_a.id)]},
            },
        ),
        (
            "CANCELLATION",
            {
                "type": "CANCELLATION",
                "title": "Service suspended on Line B",
                "description": "Vehicle shortage.",
                "scope": {"lineIds": [str(line_b.id)], "stopIds": [str(stop_2.id)]},
            },
        ),
        (
            "DIVERSION",
            {
                "type": "DIVERSION",
                "title": "Roadworks bypass",
                "description": "Detour around Central.",
                "scope": {"stopIds": [str(stop_1.id)]},
            },
        ),
        (
            "OTHER",
            {
                "type": "OTHER",
                "title": "Overnight maintenance notice",
                "description": "Reduced platform lighting.",
                "effectiveFrom": future_start,
                "effectiveTo": future_end,
                "scope": {"tripIds": [str(trip_id)]},
            },
        ),
    ]

    created_ids: dict[str, str] = {}
    for expected_type, payload in requests_by_type:
        resp = staff.post(STAFF_DISRUPTIONS_URL, payload, format="json")
        assert resp.status_code == 201
        body = resp.json()
        assert body["type"] == expected_type
        assert body["authorId"] == staff_id
        assert body["source"] == "STAFF"
        assert body["version"] == 1
        created_ids[expected_type] = body["id"]

        change = DisruptionChange.objects.get(disruption_id=body["id"])
        assert change.action == DisruptionChange.Action.REGISTERED
        assert str(change.actor_id) == staff_id
        assert change.snapshot["type"] == expected_type

    assert Disruption.objects.count() == 4

    # Verify via passenger list query (AllowAny: visitor and passenger both succeed)
    passenger_list = passenger.get(PASSENGER_DISRUPTIONS_URL)
    assert passenger_list.status_code == 200
    items = passenger_list.json()["results"]
    assert {item["type"] for item in items} == {"DELAY", "CANCELLATION", "DIVERSION", "OTHER"}

    # Verify type & scope retention via passenger detail & filtered queries
    delay_detail = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{created_ids['DELAY']}")
    assert delay_detail.status_code == 200
    delay_body = delay_detail.json()
    assert delay_body["type"] == "DELAY"
    assert delay_body["status"] == "ACTIVE"
    assert delay_body["delayMinutes"] == 15
    assert delay_body["scope"]["lineIds"] == [str(line_a.id)]
    assert delay_body["scope"]["lines"] == [{"id": str(line_a.id), "code": "LA", "name": "Line A"}]

    other_detail = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{created_ids['OTHER']}")
    assert other_detail.status_code == 200
    assert other_detail.json()["status"] == "PLANNED"
    assert other_detail.json()["scope"]["tripIds"] == [str(trip_id)]

    by_line_a = visitor.get(PASSENGER_DISRUPTIONS_URL, {"lineId": str(line_a.id)})
    assert [item["id"] for item in by_line_a.json()["results"]] == [created_ids["DELAY"]]

    by_stop_1 = visitor.get(PASSENGER_DISRUPTIONS_URL, {"stopId": str(stop_1.id)})
    assert [item["id"] for item in by_stop_1.json()["results"]] == [created_ids["DIVERSION"]]

    by_type = visitor.get(PASSENGER_DISRUPTIONS_URL, {"type": "CANCELLATION"})
    assert [item["id"] for item in by_type.json()["results"]] == [created_ids["CANCELLATION"]]


@pytest.mark.django_db
@pytest.mark.req("FR-090")
def test_closed_disruption_is_hidden_from_passenger_list_but_visible_to_staff() -> None:
    staff, _ = _login_as(RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="LC", name="Line C")
    now = datetime.now(UTC)
    active = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Active delay",
        delay_minutes=5,
        line_ids=[line.id],
    )
    closed = Disruption.objects.create(
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Resolved incident",
        status=Disruption.Status.CLOSED,
        effective_from=now - timedelta(hours=2),
        effective_to=now - timedelta(hours=1),
        closed_at=now - timedelta(hours=1),
        author_id=uuid.uuid4(),
    )

    passenger_results = APIClient().get(PASSENGER_DISRUPTIONS_URL).json()["results"]
    assert [item["id"] for item in passenger_results] == [str(active.id)]

    staff_results = staff.get(STAFF_DISRUPTIONS_URL).json()["results"]
    assert {item["id"] for item in staff_results} == {str(active.id), str(closed.id)}


@pytest.mark.django_db
@pytest.mark.req("FR-090")
def test_register_disruption_validation_errors() -> None:
    staff, _ = _login_as(RoleAssignment.Role.STAFF)
    active_line = Line.objects.create(code="L10", name="Line 10")
    inactive_line = Line.objects.create(code="L11", name="Line 11", status=Line.Status.INACTIVE)
    inactive_stop = Stop.objects.create(code="S11", name="Closed Stop", status=Stop.Status.INACTIVE)

    # Unsupported type -> 400
    bad_type = staff.post(
        STAFF_DISRUPTIONS_URL,
        {"type": "STRIKE", "title": "Invalid", "scope": {"lineIds": [str(active_line.id)]}},
        format="json",
    )
    assert bad_type.status_code == 400

    # Delay duration on non-DELAY disruption -> 422
    delay_on_cancel = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "CANCELLATION",
            "title": "Cancelled",
            "delayMinutes": 10,
            "scope": {"lineIds": [str(active_line.id)]},
        },
        format="json",
    )
    assert delay_on_cancel.status_code == 422
    assert delay_on_cancel.json()["error"]["code"] == "INVALID_DISRUPTION_DATA"

    # Invalid effective period -> 422
    bad_period = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Backwards window",
            "effectiveFrom": "2026-12-01T12:00:00Z",
            "effectiveTo": "2026-12-01T11:00:00Z",
            "scope": {"lineIds": [str(active_line.id)]},
        },
        format="json",
    )
    assert bad_period.status_code == 422
    assert bad_period.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"

    # Empty scope and open-ended period -> 422
    empty_scope = staff.post(
        STAFF_DISRUPTIONS_URL,
        {"type": "OTHER", "title": "No target or end", "scope": {}},
        format="json",
    )
    assert empty_scope.status_code == 422
    assert empty_scope.json()["error"]["code"] == "INVALID_DISRUPTION_SCOPE"

    # Inactive line / stop / unknown UUID -> 422
    for scope in (
        {"lineIds": [str(inactive_line.id)]},
        {"stopIds": [str(inactive_stop.id)]},
        {"lineIds": [str(uuid.uuid4())]},
    ):
        resp = staff.post(
            STAFF_DISRUPTIONS_URL,
            {"type": "DIVERSION", "title": "Bad scope", "scope": scope},
            format="json",
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "INVALID_DISRUPTION_SCOPE"

    # Missing disruption detail -> 404
    missing = APIClient().get(f"{PASSENGER_DISRUPTIONS_URL}/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "DISRUPTION_NOT_FOUND"


@pytest.mark.django_db
@pytest.mark.req("FR-090")
def test_register_disruption_uses_injected_clock_for_initial_status() -> None:
    line = Line.objects.create(code="LCLK", name="Clock Line")
    fixed_now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    clock = _FixedClock(fixed_now)

    active = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Immediate delay",
        line_ids=[line.id],
        clock=clock,
    )
    planned = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DIVERSION,
        title="Scheduled diversion",
        effective_from=fixed_now + timedelta(hours=2),
        line_ids=[line.id],
        clock=clock,
    )

    assert active.status == Disruption.Status.ACTIVE
    assert active.effective_from == fixed_now
    assert planned.status == Disruption.Status.PLANNED


@pytest.mark.django_db
@pytest.mark.req("FR-090")
def test_disruption_listings_are_ordered_newest_first() -> None:
    staff, _ = _login_as(RoleAssignment.Role.STAFF)
    line = Line.objects.create(code="LORD", name="Order Line")
    older = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Older disruption",
        line_ids=[line.id],
    )
    newer = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Newer disruption",
        line_ids=[line.id],
    )
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    Disruption.objects.filter(id=older.id).update(created_at=t0)
    Disruption.objects.filter(id=newer.id).update(created_at=t0 + timedelta(minutes=5))

    passenger_ids = [item["id"] for item in APIClient().get(PASSENGER_DISRUPTIONS_URL).json()["results"]]
    staff_ids = [item["id"] for item in staff.get(STAFF_DISRUPTIONS_URL).json()["results"]]
    assert passenger_ids == [str(newer.id), str(older.id)]
    assert staff_ids == [str(newer.id), str(older.id)]


@pytest.mark.django_db
@pytest.mark.req("FR-090")
def test_openapi_schema_includes_disruption_paths_and_named_enums() -> None:
    resp = APIClient().get("/api/core/v1/schema")
    assert resp.status_code == 200
    schema = yaml.safe_load(resp.content)
    paths = schema["paths"]
    assert PASSENGER_DISRUPTIONS_URL in paths
    assert f"{PASSENGER_DISRUPTIONS_URL}/{{disruption_id}}" in paths
    assert STAFF_DISRUPTIONS_URL in paths
    assert f"{STAFF_DISRUPTIONS_URL}/{{disruption_id}}" in paths

    enum_names = set(schema["components"]["schemas"].keys())
    assert "DisruptionTypeEnum" in enum_names
    assert "DisruptionStatusEnum" in enum_names
    assert "DisruptionSourceEnum" in enum_names
