"""FR-104 / A-09: staff retrieve past validations for a selected period (MET-81).

`GET /api/ticketing/v1/staff/validations?from&to` exposes the FR-082 activity selector to staff: accepted and rejected
attempts decided in [from, to), newest first, cursor-paginated, with ticket, ticket type, validator, stop, outcome and
reason, and no passenger data. Uses the FR-082 activity fixture (two periods, three validators, two ticket types).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any  # Any: JSON response items and fixture values

import pytest
from rest_framework.test import APIClient

from tickets.models import ValidationAttempt
from tickets.tests.test_validation_activity_filters import _seed_activity_fixture

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-104")]
URL = "/api/ticketing/v1/staff/validations"


@pytest.fixture
def activity() -> dict[str, Any]:
    return _seed_activity_fixture(uuid.uuid4())


@pytest.fixture
def staff(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> APIClient:
    return api_client_for(uuid.uuid4(), "staff")


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _window(t0: datetime, start: timedelta, end: timedelta) -> dict[str, str]:
    return {"from": _iso(t0 + start), "to": _iso(t0 + end)}


def _pages(client: APIClient, params: dict[str, Any]) -> list[dict[str, Any]]:
    items, response = [], client.get(URL, params)
    while True:
        assert response.status_code == 200, response.content
        body = response.json()
        items += body["results"]
        if not body.get("next"):
            return items
        response = client.get(body["next"])


def test_validations_in_the_period_with_both_outcomes_newest_first(staff: APIClient, activity: dict[str, Any]) -> None:
    o = activity["outcomes"]
    items = _pages(staff, _window(activity["t0"], timedelta(0), timedelta(hours=3)))
    assert [i["id"] for i in items] == [str(o["o3"].attempt_id), str(o["o2"].attempt_id), str(o["o1"].attempt_id)]
    assert [(i["result"], i["reason"]) for i in items] == [
        ("ACCEPTED", None), ("REJECTED", "NO_JOURNEYS_LEFT"), ("ACCEPTED", None)
    ]  # fmt: skip


def test_the_period_is_half_open(staff: APIClient, activity: dict[str, Any]) -> None:
    o, t0 = activity["outcomes"], activity["t0"]
    # o2 is decided exactly at `from` (included); o3 exactly at `to` (excluded).
    items = _pages(staff, _window(t0, timedelta(hours=1), timedelta(hours=2)))
    assert [i["id"] for i in items] == [str(o["o2"].attempt_id)]


def test_each_item_names_ticket_type_validator_and_stop_and_no_passenger(
    staff: APIClient, activity: dict[str, Any]
) -> None:
    o, t0 = activity["outcomes"], activity["t0"]
    items = {i["id"]: i for i in _pages(staff, _window(t0, timedelta(0), timedelta(days=2)))}
    first = items[str(o["o1"].attempt_id)]
    assert first["ticketId"] == str(o["o1"].ticket_id)
    assert first["ticketTypeId"] == str(activity["single_type"].id) and first["ticketTypeCode"] == "SINGLE_FR082"
    assert first["validatorId"] == str(activity["val_a1"].id) and first["stopId"] == str(activity["stop_a"])
    unknown = items[str(o["o5"].attempt_id)]
    assert (unknown["result"], unknown["reason"], unknown["ticketId"], unknown["ticketTypeId"]) == (
        "REJECTED", "UNKNOWN_TICKET", None, None)  # fmt: skip
    assert unknown["presentedTicketId"]
    for item in items.values():
        assert not {"passengerId", "passenger", "email", "name"} & set(item), item


def test_filters_by_outcome_validator_stop_and_ticket_type(staff: APIClient, activity: dict[str, Any]) -> None:
    o, window = activity["outcomes"], _window(activity["t0"], timedelta(0), timedelta(days=2))

    def ids(**extra: Any) -> set[str]:
        return {i["id"] for i in _pages(staff, {**window, **extra})}

    assert ids(result="REJECTED") == {str(o[k].attempt_id) for k in ("o2", "o4", "o5")}
    assert ids(result="ACCEPTED") == {str(o[k].attempt_id) for k in ("o1", "o3")}
    assert ids(validatorId=str(activity["val_b1"].id)) == {str(o[k].attempt_id) for k in ("o3", "o5")}
    assert ids(stopId=str(activity["stop_a"])) == {str(o[k].attempt_id) for k in ("o1", "o2", "o4")}
    assert ids(ticketTypeId=str(activity["ten_type"].id)) == {str(o[k].attempt_id) for k in ("o3", "o4")}


def test_pages_together_equal_the_stored_records(staff: APIClient, activity: dict[str, Any]) -> None:
    t0 = activity["t0"]
    paged = _pages(staff, {**_window(t0, timedelta(0), timedelta(days=2)), "limit": 2})
    stored = ValidationAttempt.objects.filter(decided_at__gte=t0, decided_at__lt=t0 + timedelta(days=2))
    assert len(paged) == 5 == stored.count()
    by_id = {str(a.id): a for a in stored}
    for item in paged:
        record = by_id[item["id"]]
        assert (item["result"], item["reason"]) == (record.result, record.reason)
        assert datetime.fromisoformat(item["decidedAt"].replace("Z", "+00:00")) == record.decided_at


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"from": "2026-12-04T08:00:00Z"},
        {"to": "2026-12-04T08:00:00Z"},
        {"from": "2026-12-04T09:00:00Z", "to": "2026-12-04T08:00:00Z"},
        {"from": "2026-12-04T08:00:00Z", "to": "2026-12-04T08:00:00Z"},
        {"from": "not-a-time", "to": "2026-12-04T08:00:00Z"},
        {"from": "2026-12-04T08:00:00Z", "to": "2026-12-05T08:00:00Z", "result": "MAYBE"},
    ],
)
def test_an_invalid_period_or_filter_is_a_validation_error(staff: APIClient, params: dict[str, str]) -> None:
    response = staff.get(URL, params)
    assert response.status_code == 400 and response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_only_staff_may_read_validation_history(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> None:
    window = {"from": "2026-12-04T00:00:00Z", "to": "2026-12-05T00:00:00Z"}
    assert APIClient().get(URL, window).status_code == 401
    assert api_client_for(uuid.uuid4(), "passenger").get(URL, window).status_code == 403


def test_a_period_older_than_twelve_months_is_answered_with_a_retention_notice(
    staff: APIClient, activity: dict[str, Any]
) -> None:
    now = datetime.now(UTC)
    old = staff.get(URL, {"from": _iso(now - timedelta(days=400)), "to": _iso(now)})
    assert old.status_code == 200 and "A-09" in old["X-Retention-Notice"]
    assert len(old.json()["results"]) == 5  # everything retained is still returned
    recent = staff.get(URL, _window(activity["t0"], timedelta(0), timedelta(days=2)))
    assert "X-Retention-Notice" not in recent
