"""NFR-057: staff changes to ticket types leave an append-only audit record (MET-120)."""

import json
import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from audit import services as audit_services
from audit.models import AuditRecord
from ticket_types.models import TicketType

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("NFR-057")]

TYPES_URL = "/api/ticketing/v1/staff/ticket-types"
AUDIT_URL = "/api/ticketing/v1/staff/audit"


@pytest.fixture
def staff_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def staff(api_client_for: Callable[[uuid.UUID, str], APIClient], staff_id: uuid.UUID) -> APIClient:
    return api_client_for(staff_id, "staff")


def _create(staff: APIClient, code: str = "AUDIT_1", correlation: str = "nfr057-create") -> dict[str, object]:
    response = staff.post(
        TYPES_URL,
        {"code": code, "name": "Audit type", "description": "d", "priceCents": 200, "currency": "EUR",
         "terms": {"journeys": 2}},
        format="json",
        HTTP_X_CORRELATION_ID=correlation,
    )  # fmt: skip
    assert response.status_code == 201, response.content
    return response.json()


def test_create_records_one_entry_with_actor_action_entity_and_correlation(
    staff: APIClient, staff_id: uuid.UUID
) -> None:
    created = _create(staff)

    record = AuditRecord.objects.get()
    assert record.action == "ticket_type.created"
    assert (record.entity_type, str(record.entity_id)) == ("ticket_type", created["id"])
    assert (record.actor_id, record.actor_role) == (staff_id, "staff")
    assert record.correlation_id == "nfr057-create"
    assert record.changes["code"] == {"before": None, "after": "AUDIT_1"}
    assert record.changes["price_cents"] == {"before": None, "after": 200}
    assert record.occurred_at <= timezone.now()


def test_update_records_only_the_changed_fields(staff: APIClient) -> None:
    created = _create(staff)
    response = staff.patch(f"{TYPES_URL}/{created['id']}", {"priceCents": 350}, format="json")
    assert response.status_code == 200

    record = AuditRecord.objects.get(action="ticket_type.updated")
    assert record.changes == {"price_cents": {"before": 200, "after": 350}}
    assert AuditRecord.objects.count() == 2


def test_retire_records_the_status_change(staff: APIClient) -> None:
    created = _create(staff)
    assert staff.post(f"{TYPES_URL}/{created['id']}/retire").status_code == 200

    record = AuditRecord.objects.get(action="ticket_type.retired")
    assert record.changes["status"] == {"before": "ACTIVE", "after": "RETIRED"}


def test_rejected_or_failed_edits_record_nothing(staff: APIClient) -> None:
    created = _create(staff)
    assert staff.patch(f"{TYPES_URL}/{created['id']}", {"terms": {"journeys": 0}}, format="json").status_code == 422
    assert staff.post(f"{TYPES_URL}/{uuid.uuid4()}/retire").status_code == 404
    assert staff.post(TYPES_URL, {"code": ""}, format="json").status_code in (400, 422)
    assert list(AuditRecord.objects.values_list("action", flat=True)) == ["ticket_type.created"]


def test_a_failed_audit_write_rolls_the_change_back(staff: APIClient, monkeypatch: pytest.MonkeyPatch) -> None:
    created = _create(staff)

    def broken(**_kwargs: object) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(audit_services, "_insert_record", broken)
    response = staff.patch(f"{TYPES_URL}/{created['id']}", {"priceCents": 999}, format="json")

    assert response.status_code == 500
    assert TicketType.objects.get(id=created["id"]).price_cents == 200
    assert AuditRecord.objects.count() == 1  # only the create


def test_records_are_append_only(staff: APIClient) -> None:
    _create(staff)
    record = AuditRecord.objects.get()
    record.action = "tampered"
    with pytest.raises(ValueError):
        record.save()
    with pytest.raises(ValueError):
        record.delete()
    with pytest.raises(ValueError):
        AuditRecord.objects.filter(id=record.id).update(action="tampered")
    with pytest.raises(ValueError):
        AuditRecord.objects.filter(id=record.id).delete()
    assert AuditRecord.objects.get().action == "ticket_type.created"


def test_read_api_filters_and_paginates_newest_first(
    staff: APIClient, api_client_for: Callable[[uuid.UUID, str], APIClient], staff_id: uuid.UUID
) -> None:
    first = _create(staff, "AUDIT_A")
    second = _create(staff, "AUDIT_B")
    other_staff_id = uuid.uuid4()
    api_client_for(other_staff_id, "staff").patch(f"{TYPES_URL}/{second['id']}", {"name": "Renamed"}, format="json")

    everything = staff.get(AUDIT_URL).json()["results"]
    assert [r["action"] for r in everything] == ["ticket_type.updated", "ticket_type.created", "ticket_type.created"]

    by_entity = staff.get(AUDIT_URL, {"entityType": "ticket_type", "entityId": second["id"]}).json()["results"]
    assert {r["entityId"] for r in by_entity} == {second["id"]}
    assert len(by_entity) == 2
    by_actor = staff.get(AUDIT_URL, {"actorId": str(other_staff_id)}).json()["results"]
    assert [r["action"] for r in by_actor] == ["ticket_type.updated"]
    assert by_actor[0]["changes"] == {"name": {"before": "Audit type", "after": "Renamed"}}

    now = timezone.now()
    assert staff.get(AUDIT_URL, {"to": (now - timedelta(days=1)).isoformat()}).json()["results"] == []
    assert len(staff.get(AUDIT_URL, {"from": (now - timedelta(days=1)).isoformat()}).json()["results"]) == 3

    page = staff.get(AUDIT_URL, {"limit": 2}).json()
    assert len(page["results"]) == 2 and page["next"]
    rest = staff.get(page["next"]).json()["results"]
    assert len({r["id"] for r in page["results"] + rest}) == 3
    assert first["id"] in {r["entityId"] for r in page["results"] + rest}
    assert staff.get(AUDIT_URL, {"entityId": "not-a-uuid"}).status_code == 400


def test_read_api_is_staff_only(staff: APIClient, api_client_for: Callable[[uuid.UUID, str], APIClient]) -> None:
    _create(staff)
    visitor = APIClient().get(AUDIT_URL)
    assert visitor.status_code == 401
    assert visitor.json()["error"]["code"]
    passenger = api_client_for(uuid.uuid4(), "passenger").get(AUDIT_URL)
    assert passenger.status_code == 403
    assert passenger.json()["error"]["code"]


def test_records_and_responses_hold_no_personal_data(staff: APIClient) -> None:
    _create(staff)
    stored = json.dumps(list(AuditRecord.objects.values("changes", "actor_role", "action", "correlation_id")))
    served = staff.get(AUDIT_URL).content.decode()
    for text in (stored, served):
        assert "@" not in text
        for key in ("email", "fullName", "phone", "password", "token"):
            assert f'"{key}' not in text


def test_read_api_query_count_does_not_grow_with_records(staff: APIClient) -> None:
    def queries() -> int:
        with CaptureQueriesContext(connection) as captured:
            assert staff.get(AUDIT_URL).status_code == 200
        return len(captured.captured_queries)

    _create(staff, "AUDIT_Q1")
    few = queries()
    for i in range(12):
        _create(staff, f"AUDIT_Q{i + 2}")
    assert queries() == few <= 2
