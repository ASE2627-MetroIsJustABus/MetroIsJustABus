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


def _login_as(role: str) -> tuple[APIClient, str]:
    email = f"{role.lower()}-{uuid.uuid4().hex[:8]}@example.com"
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
@pytest.mark.req("FR-092")
def test_staff_can_edit_disruption_details_period_scope_and_reflect_in_passenger_views() -> None:
    staff, staff_id = _login_as(RoleAssignment.Role.STAFF)
    visitor = APIClient()
    line_1 = Line.objects.create(code="L92A", name="Line 92A")
    stop_1 = Stop.objects.create(code="S92A", name="Stop 92A")
    trip_1 = uuid.uuid4()

    now = datetime.now(UTC)
    created = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Minor delay on L92A",
            "description": "Traffic buildup",
            "delayMinutes": 10,
            "effectiveFrom": (now + timedelta(minutes=30)).isoformat(),
            "effectiveTo": (now + timedelta(hours=2)).isoformat(),
            "scope": {"lineIds": [str(line_1.id)]},
        },
        format="json",
    )
    assert created.status_code == 201
    disruption_id = created.json()["id"]
    assert created.json()["status"] == "PLANNED"
    assert created.json()["version"] == 1
    assert created.json()["closedAt"] is None

    # No-op PATCH keeps version and audit trail unchanged.
    noop = staff.patch(f"{STAFF_DISRUPTIONS_URL}/{disruption_id}", {}, format="json")
    assert noop.status_code == 200
    assert noop.json()["version"] == 1

    new_start = (now - timedelta(minutes=10)).isoformat()
    new_end = (now + timedelta(hours=3)).isoformat()
    updated = staff.patch(
        f"{STAFF_DISRUPTIONS_URL}/{disruption_id}",
        {
            "type": "DIVERSION",
            "title": "Route diverted past Stop 92A",
            "description": "Roadworks on Avenida Central",
            "effectiveFrom": new_start,
            "effectiveTo": new_end,
            "scope": {"lineIds": [], "stopIds": [str(stop_1.id)], "tripIds": [str(trip_1)]},
        },
        format="json",
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["type"] == "DIVERSION"
    assert body["status"] == "ACTIVE"
    assert body["title"] == "Route diverted past Stop 92A"
    assert body["description"] == "Roadworks on Avenida Central"
    assert body["delayMinutes"] is None
    assert body["version"] == 2
    assert body["scope"]["lineIds"] == []
    assert body["scope"]["stopIds"] == [str(stop_1.id)]
    assert body["scope"]["tripIds"] == [str(trip_1)]

    changes = list(DisruptionChange.objects.filter(disruption_id=disruption_id).order_by("occurred_at", "id"))
    assert [change.action for change in changes] == [
        DisruptionChange.Action.REGISTERED,
        DisruptionChange.Action.UPDATED,
    ]
    assert str(changes[1].actor_id) == staff_id
    assert changes[1].snapshot["version"] == 2
    assert changes[1].snapshot["scope"]["stopIds"] == [str(stop_1.id)]

    # Passenger queries immediately reflect updated details and replaced scope.
    old_line_list = visitor.get(PASSENGER_DISRUPTIONS_URL, {"lineId": str(line_1.id)})
    assert old_line_list.status_code == 200
    assert old_line_list.json()["results"] == []

    new_stop_list = visitor.get(PASSENGER_DISRUPTIONS_URL, {"stopId": str(stop_1.id)})
    assert new_stop_list.status_code == 200
    assert [item["id"] for item in new_stop_list.json()["results"]] == [disruption_id]

    detail = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{disruption_id}")
    assert detail.status_code == 200
    assert detail.json()["title"] == "Route diverted past Stop 92A"
    assert detail.json()["version"] == 2


@pytest.mark.django_db
@pytest.mark.req("FR-092")
def test_staff_can_extend_disruption_period_and_passenger_queries_reflect_extension() -> None:
    staff, _ = _login_as(RoleAssignment.Role.STAFF)
    visitor = APIClient()
    line = Line.objects.create(code="L92B", name="Line 92B")

    now = datetime.now(UTC)
    first_end = now + timedelta(hours=1)
    extended_end = now + timedelta(hours=3)
    created = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "OTHER",
            "title": "Bridge inspection",
            "effectiveFrom": now.isoformat(),
            "effectiveTo": first_end.isoformat(),
            "scope": {"lineIds": [str(line.id)]},
        },
        format="json",
    )
    assert created.status_code == 201
    disruption_id = created.json()["id"]

    probe_time = (now + timedelta(hours=2)).isoformat()
    before_extend = visitor.get(PASSENGER_DISRUPTIONS_URL, {"at": probe_time})
    assert before_extend.status_code == 200
    assert before_extend.json()["results"] == []

    extended = staff.post(
        f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/extend",
        {"effectiveTo": extended_end.isoformat()},
        format="json",
    )
    assert extended.status_code == 200
    assert extended.json()["version"] == 2

    after_extend = visitor.get(PASSENGER_DISRUPTIONS_URL, {"at": probe_time})
    assert after_extend.status_code == 200
    assert [item["id"] for item in after_extend.json()["results"]] == [disruption_id]

    detail = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{disruption_id}")
    assert detail.status_code == 200
    assert detail.json()["version"] == 2
    assert datetime.fromisoformat(detail.json()["effectiveTo"]) == extended_end

    changes = list(DisruptionChange.objects.filter(disruption_id=disruption_id).order_by("occurred_at", "id"))
    assert [change.action for change in changes] == [
        DisruptionChange.Action.REGISTERED,
        DisruptionChange.Action.UPDATED,
    ]


@pytest.mark.django_db
@pytest.mark.req("FR-092")
def test_staff_can_close_disruption_idempotently_and_passenger_list_hides_it() -> None:
    staff, staff_id = _login_as(RoleAssignment.Role.STAFF)
    visitor = APIClient()
    line = Line.objects.create(code="L92C", name="Line 92C")

    created = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "CANCELLATION",
            "title": "Service suspended",
            "scope": {"lineIds": [str(line.id)]},
        },
        format="json",
    )
    assert created.status_code == 201
    disruption_id = created.json()["id"]

    closed = staff.post(f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/close", format="json")
    assert closed.status_code == 200
    closed_body = closed.json()
    assert closed_body["status"] == "CLOSED"
    assert closed_body["closedAt"] is not None
    assert closed_body["version"] == 2

    # Closing an already closed disruption is idempotent and preserves version/audit trail.
    closed_again = staff.post(f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/close", format="json")
    assert closed_again.status_code == 200
    assert closed_again.json()["version"] == 2
    assert closed_again.json()["closedAt"] == closed_body["closedAt"]

    passenger_list = visitor.get(PASSENGER_DISRUPTIONS_URL)
    assert passenger_list.status_code == 200
    assert passenger_list.json()["results"] == []

    passenger_detail = visitor.get(f"{PASSENGER_DISRUPTIONS_URL}/{disruption_id}")
    assert passenger_detail.status_code == 200
    assert passenger_detail.json()["status"] == "CLOSED"
    assert passenger_detail.json()["closedAt"] == closed_body["closedAt"]

    staff_list = staff.get(STAFF_DISRUPTIONS_URL, {"status": "CLOSED"})
    assert staff_list.status_code == 200
    assert [item["id"] for item in staff_list.json()["results"]] == [disruption_id]

    changes = list(DisruptionChange.objects.filter(disruption_id=disruption_id).order_by("occurred_at", "id"))
    assert [change.action for change in changes] == [
        DisruptionChange.Action.REGISTERED,
        DisruptionChange.Action.CLOSED,
    ]
    assert str(changes[1].actor_id) == staff_id
    assert changes[1].snapshot["closedAt"] == closed_body["closedAt"]


@pytest.mark.django_db
@pytest.mark.req("FR-092")
def test_edit_and_extend_validation_and_closed_conflicts() -> None:
    staff, _ = _login_as(RoleAssignment.Role.STAFF)
    active_line = Line.objects.create(code="L92D", name="Line 92D")
    inactive_line = Line.objects.create(code="L92I", name="Inactive Line", status=Line.Status.INACTIVE)
    now = datetime.now(UTC)

    open_ended = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Open disruption",
        line_ids=[active_line.id],
    )
    bounded = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.CANCELLATION,
        title="Bounded cancellation",
        effective_from=now,
        effective_to=now + timedelta(hours=1),
        line_ids=[active_line.id],
    )

    assert staff.patch(f"{STAFF_DISRUPTIONS_URL}/{bounded.id}", {"title": "   "}, format="json").status_code == 422
    bad_delay = staff.patch(f"{STAFF_DISRUPTIONS_URL}/{bounded.id}", {"delayMinutes": 5}, format="json")
    assert bad_delay.status_code == 422

    bad_period = staff.patch(
        f"{STAFF_DISRUPTIONS_URL}/{bounded.id}",
        {"effectiveTo": (now - timedelta(minutes=5)).isoformat()},
        format="json",
    )
    assert bad_period.status_code == 422

    bad_line = staff.patch(
        f"{STAFF_DISRUPTIONS_URL}/{bounded.id}",
        {"scope": {"lineIds": [str(inactive_line.id)]}},
        format="json",
    )
    assert bad_line.status_code == 422

    empty_scope = staff.patch(
        f"{STAFF_DISRUPTIONS_URL}/{open_ended.id}",
        {"scope": {"lineIds": [], "stopIds": [], "tripIds": []}},
        format="json",
    )
    assert empty_scope.status_code == 422

    # Cannot extend open-ended disruptions or shorten via /extend.
    extend_open = staff.post(
        f"{STAFF_DISRUPTIONS_URL}/{open_ended.id}/extend",
        {"effectiveTo": (now + timedelta(hours=2)).isoformat()},
        format="json",
    )
    assert extend_open.status_code == 422

    shorten_extend = staff.post(
        f"{STAFF_DISRUPTIONS_URL}/{bounded.id}/extend",
        {"effectiveTo": (now + timedelta(minutes=30)).isoformat()},
        format="json",
    )
    assert shorten_extend.status_code == 422

    # Closing prevents subsequent edits and extensions with 409 DISRUPTION_ALREADY_CLOSED.
    assert staff.post(f"{STAFF_DISRUPTIONS_URL}/{bounded.id}/close", format="json").status_code == 200
    closed_patch = staff.patch(f"{STAFF_DISRUPTIONS_URL}/{bounded.id}", {"title": "Too late"}, format="json")
    assert closed_patch.status_code == 409
    assert closed_patch.json()["error"]["code"] == "DISRUPTION_ALREADY_CLOSED"

    closed_extend = staff.post(
        f"{STAFF_DISRUPTIONS_URL}/{bounded.id}/extend",
        {"effectiveTo": (now + timedelta(hours=4)).isoformat()},
        format="json",
    )
    assert closed_extend.status_code == 409
    assert closed_extend.json()["error"]["code"] == "DISRUPTION_ALREADY_CLOSED"

    missing_id = uuid.uuid4()
    assert staff.patch(f"{STAFF_DISRUPTIONS_URL}/{missing_id}", {"title": "X"}, format="json").status_code == 404
    missing_extend = staff.post(
        f"{STAFF_DISRUPTIONS_URL}/{missing_id}/extend",
        {"effectiveTo": (now + timedelta(hours=2)).isoformat()},
        format="json",
    )
    assert missing_extend.status_code == 404
    assert staff.post(f"{STAFF_DISRUPTIONS_URL}/{missing_id}/close", format="json").status_code == 404


@pytest.mark.django_db
@pytest.mark.req("FR-092")
def test_disruption_lifecycle_permissions_and_openapi_schema() -> None:
    line = Line.objects.create(code="L92P", name="Line 92P")
    disruption = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Authz test disruption",
        effective_from=datetime.now(UTC),
        effective_to=datetime.now(UTC) + timedelta(hours=1),
        line_ids=[line.id],
    )
    visitor = APIClient()
    passenger, _ = _login_as(RoleAssignment.Role.PASSENGER)
    extend_payload = {"effectiveTo": (datetime.now(UTC) + timedelta(hours=2)).isoformat()}

    visitor_patch = visitor.patch(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}", {"title": "No"}, format="json")
    assert visitor_patch.status_code == 401
    visitor_extend = visitor.post(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}/extend", extend_payload, format="json")
    assert visitor_extend.status_code == 401
    visitor_close = visitor.post(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}/close", format="json")
    assert visitor_close.status_code == 401

    passenger_patch = passenger.patch(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}", {"title": "No"}, format="json")
    assert passenger_patch.status_code == 403
    passenger_extend = passenger.post(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}/extend", extend_payload, format="json")
    assert passenger_extend.status_code == 403
    passenger_close = passenger.post(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}/close", format="json")
    assert passenger_close.status_code == 403

    schema_response = visitor.get("/api/core/v1/schema")
    assert schema_response.status_code == 200
    schema = yaml.safe_load(schema_response.content.decode("utf-8"))
    assert "patch" in schema["paths"]["/api/core/v1/staff/disruptions/{disruption_id}"]
    assert "post" in schema["paths"]["/api/core/v1/staff/disruptions/{disruption_id}/extend"]
    assert "post" in schema["paths"]["/api/core/v1/staff/disruptions/{disruption_id}/close"]
    close_op = schema["paths"]["/api/core/v1/staff/disruptions/{disruption_id}/close"]["post"]
    ref = close_op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    schema_name = ref.rsplit("/", 1)[-1]
    assert "closedAt" in schema["components"]["schemas"][schema_name]["properties"]
