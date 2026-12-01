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


def _login_staff(*, label: str, full_name: str) -> tuple[APIClient, str, str]:
    email = f"{label}-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    user = create_user_credentials(
        email=email,
        password=password,
        full_name=full_name,
        contact_email=email,
        role=RoleAssignment.Role.STAFF,
    )
    client = APIClient()
    response = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert response.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return authed, str(user.id), email


def _login_passenger() -> APIClient:
    email = f"passenger-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    create_user_credentials(
        email=email,
        password=password,
        full_name="Passenger User",
        contact_email=email,
        role=RoleAssignment.Role.PASSENGER,
    )
    client = APIClient()
    response = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert response.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return authed


@pytest.mark.django_db
@pytest.mark.req("FR-095")
def test_disruption_history_retains_authorship_timestamps_and_prior_snapshots() -> None:
    staff_one, staff_one_id, staff_one_email = _login_staff(label="staff1", full_name="Alice Staff")
    staff_two, staff_two_id, staff_two_email = _login_staff(label="staff2", full_name="Bob Staff")
    line = Line.objects.create(code="L95", name="Line 95")
    stop = Stop.objects.create(code="S95", name="Stop 95")

    now = datetime.now(UTC)
    created = staff_one.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Initial delay on L95",
            "description": "Signal inspection",
            "delayMinutes": 10,
            "effectiveFrom": (now + timedelta(minutes=15)).isoformat(),
            "effectiveTo": (now + timedelta(hours=1)).isoformat(),
            "scope": {"lineIds": [str(line.id)]},
        },
        HTTP_X_CORRELATION_ID="corr-register-1",
        format="json",
    )
    assert created.status_code == 201
    disruption_id = created.json()["id"]

    patched = staff_two.patch(
        f"{STAFF_DISRUPTIONS_URL}/{disruption_id}",
        {
            "title": "Escalated delay on L95",
            "delayMinutes": 25,
            "scope": {"lineIds": [str(line.id)], "stopIds": [str(stop.id)]},
        },
        HTTP_X_CORRELATION_ID="corr-update-2",
        format="json",
    )
    assert patched.status_code == 200

    extended = staff_one.post(
        f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/extend",
        {"effectiveTo": (now + timedelta(hours=3)).isoformat()},
        HTTP_X_CORRELATION_ID="corr-extend-3",
        format="json",
    )
    assert extended.status_code == 200

    closed = staff_two.post(
        f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/close",
        HTTP_X_CORRELATION_ID="corr-close-4",
        format="json",
    )
    assert closed.status_code == 200

    history = staff_one.get(f"{STAFF_DISRUPTIONS_URL}/{disruption_id}/history")
    assert history.status_code == 200
    items = history.json()["results"]
    assert [item["action"] for item in items] == ["REGISTERED", "UPDATED", "UPDATED", "CLOSED"]
    assert [item["snapshot"]["version"] for item in items] == [1, 2, 3, 4]

    reg_entry, patch_entry, extend_entry, close_entry = items
    assert reg_entry["disruptionId"] == disruption_id
    assert reg_entry["actorId"] == staff_one_id
    assert reg_entry["actorEmail"] == staff_one_email
    assert reg_entry["actorFullName"] == "Alice Staff"
    assert reg_entry["correlationId"] == "corr-register-1"
    assert reg_entry["snapshot"]["title"] == "Initial delay on L95"
    assert reg_entry["snapshot"]["delayMinutes"] == 10
    assert reg_entry["snapshot"]["scope"]["stopIds"] == []

    assert patch_entry["actorId"] == staff_two_id
    assert patch_entry["actorEmail"] == staff_two_email
    assert patch_entry["actorFullName"] == "Bob Staff"
    assert patch_entry["correlationId"] == "corr-update-2"
    assert patch_entry["snapshot"]["title"] == "Escalated delay on L95"
    assert patch_entry["snapshot"]["delayMinutes"] == 25
    assert patch_entry["snapshot"]["scope"]["stopIds"] == [str(stop.id)]

    assert extend_entry["actorId"] == staff_one_id
    assert extend_entry["correlationId"] == "corr-extend-3"

    assert close_entry["actorId"] == staff_two_id
    assert close_entry["correlationId"] == "corr-close-4"
    assert close_entry["snapshot"]["status"] == "CLOSED"
    assert close_entry["snapshot"]["closedAt"] is not None

    timestamps = [datetime.fromisoformat(item["occurredAt"]) for item in items]
    assert timestamps == sorted(timestamps)


@pytest.mark.django_db
@pytest.mark.req("FR-095")
def test_disruption_change_records_are_append_only_and_support_pagination() -> None:
    staff, _, _ = _login_staff(label="staff", full_name="History Paginator")
    synthetic_actor_id = uuid.uuid4()
    now = datetime.now(UTC)

    disruption = register_disruption(
        actor_id=synthetic_actor_id,
        disruption_type=Disruption.DisruptionType.OTHER,
        title="Platform work",
        effective_from=now - timedelta(minutes=5),
        effective_to=now + timedelta(hours=1),
    )

    first_patch = staff.patch(
        f"{STAFF_DISRUPTIONS_URL}/{disruption.id}",
        {"title": "Platform work phase 2"},
        format="json",
    )
    assert first_patch.status_code == 200
    second_patch = staff.patch(
        f"{STAFF_DISRUPTIONS_URL}/{disruption.id}",
        {"description": "North stairs closed"},
        format="json",
    )
    assert second_patch.status_code == 200

    first_record = DisruptionChange.objects.filter(disruption=disruption).order_by("occurred_at", "id").first()
    assert first_record is not None

    first_record.action = DisruptionChange.Action.CLOSED
    with pytest.raises(ValueError, match="append-only"):
        first_record.save()
    with pytest.raises(ValueError, match="append-only"):
        first_record.delete()
    with pytest.raises(ValueError, match="append-only"):
        DisruptionChange.objects.filter(id=first_record.id).update(correlation_id="tampered")
    with pytest.raises(ValueError, match="append-only"):
        DisruptionChange.objects.filter(id=first_record.id).delete()
    with pytest.raises(ValueError, match="append-only"):
        disruption.changes.all().delete()

    page_one = staff.get(f"{STAFF_DISRUPTIONS_URL}/{disruption.id}/history", {"limit": 2})
    assert page_one.status_code == 200
    body_one = page_one.json()
    assert len(body_one["results"]) == 2
    assert body_one["results"][0]["actorId"] == str(synthetic_actor_id)
    assert body_one["results"][0]["actorEmail"] is None
    assert body_one["results"][0]["actorFullName"] is None
    assert body_one["next"] is not None

    page_two = staff.get(body_one["next"])
    assert page_two.status_code == 200
    body_two = page_two.json()
    assert len(body_two["results"]) == 1
    assert [item["action"] for item in body_one["results"] + body_two["results"]] == [
        "REGISTERED",
        "UPDATED",
        "UPDATED",
    ]


@pytest.mark.django_db
@pytest.mark.req("FR-095")
def test_disruption_history_enforces_staff_rbac_404_and_openapi_schema() -> None:
    staff, staff_id, _ = _login_staff(label="staff", full_name="RBAC Staff")
    passenger = _login_passenger()
    visitor = APIClient()

    now = datetime.now(UTC)
    disruption = register_disruption(
        actor_id=uuid.UUID(staff_id),
        disruption_type=Disruption.DisruptionType.OTHER,
        title="RBAC history check",
        effective_from=now - timedelta(minutes=5),
        effective_to=now + timedelta(hours=1),
    )

    history_url = f"{STAFF_DISRUPTIONS_URL}/{disruption.id}/history"
    assert visitor.get(history_url).status_code == 401
    assert passenger.get(history_url).status_code == 403

    missing = staff.get(f"{STAFF_DISRUPTIONS_URL}/{uuid.uuid4()}/history")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "DISRUPTION_NOT_FOUND"

    schema_response = visitor.get("/api/core/v1/schema")
    assert schema_response.status_code == 200
    schema = yaml.safe_load(schema_response.content.decode("utf-8"))
    history_path = "/api/core/v1/staff/disruptions/{disruption_id}/history"
    assert "get" in schema["paths"][history_path]
    history_op = schema["paths"][history_path]["get"]
    assert "200" in history_op["responses"]
