"""FR-104 / A-09: staff retrieve past disruptions for a selected period (MET-81).

The staff list (`GET /api/core/v1/staff/disruptions`) returns every disruption whose operating period overlaps the
half-open window [periodFrom, periodTo), closed ones included. A window starting more than 12 months ago is still
answered with what is retained, plus the `X-Retention-Notice` header (A-09; nothing expires automatically).
"""

from datetime import timedelta
from typing import Any  # Any: JSON response items

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.models import Disruption
from disruptions.tests.test_disruption_scopes import _login_staff
from network.models import Line, Stop

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-104")]
URL = "/api/core/v1/staff/disruptions"


@pytest.fixture
def history() -> dict[str, Any]:
    staff = _login_staff()
    t = (timezone.now() - timedelta(days=10)).replace(microsecond=0)
    l1, l2 = Line.objects.create(code="H1", name="History one"), Line.objects.create(code="H2", name="History two")
    s1 = Stop.objects.create(code="HS1", name="History stop")
    ids: dict[str, str] = {}

    def make(title: str, scope: dict[str, list[str]], start: timedelta, end: timedelta | None) -> None:
        body: dict[str, Any] = {"type": "OTHER", "title": title, "scope": scope,
                                "effectiveFrom": (t + start).isoformat(),
                                "effectiveTo": (t + end).isoformat() if end is not None else None}  # fmt: skip
        response = staff.post(URL, body, format="json")
        assert response.status_code == 201, response.content
        ids[title] = response.json()["id"]

    make("ends at from", {"lineIds": [str(l1.id)]}, -timedelta(hours=2), timedelta(0))
    make("starts at to", {"lineIds": [str(l1.id)]}, timedelta(hours=4), timedelta(hours=6))
    make("inside, closed", {"lineIds": [str(l1.id)]}, timedelta(hours=1), timedelta(hours=2))
    make("spans the window", {"lineIds": [str(l2.id)]}, -timedelta(days=1), timedelta(days=1))
    make("open-ended", {"stopIds": [str(s1.id)]}, -timedelta(days=5), None)
    make("long before", {"lineIds": [str(l1.id)]}, -timedelta(days=20), -timedelta(days=19))
    assert staff.post(f"{URL}/{ids['inside, closed']}/close", {}, format="json").status_code == 200
    window = {"periodFrom": t.isoformat(), "periodTo": (t + timedelta(hours=4)).isoformat()}
    return {"staff": staff, "t": t, "ids": ids, "window": window, "l1": str(l1.id), "s1": str(s1.id)}


def _all_pages(client: APIClient, params: dict[str, Any]) -> list[dict[str, Any]]:
    items, response = [], client.get(URL, params)
    while True:
        assert response.status_code == 200, response.content
        body = response.json()
        items += body["results"]
        if not body.get("next"):
            return items
        response = client.get(body["next"])


def test_the_window_returns_overlapping_disruptions_and_excludes_both_edges(history: dict[str, Any]) -> None:
    titles = sorted(item["title"] for item in _all_pages(history["staff"], history["window"]))
    # "ends at from" ends exactly at periodFrom and "starts at to" starts exactly at periodTo: neither overlaps.
    assert titles == ["inside, closed", "open-ended", "spans the window"]


def test_closed_disruptions_are_included_for_staff(history: dict[str, Any]) -> None:
    items = {item["title"]: item for item in _all_pages(history["staff"], history["window"])}
    assert items["inside, closed"]["status"] == "CLOSED"


def test_line_and_stop_filters_narrow_the_window(history: dict[str, Any]) -> None:
    staff, window = history["staff"], history["window"]
    assert [i["title"] for i in _all_pages(staff, {**window, "lineId": history["l1"]})] == ["inside, closed"]
    assert [i["title"] for i in _all_pages(staff, {**window, "stopId": history["s1"]})] == ["open-ended"]


def test_pages_together_equal_the_stored_records(history: dict[str, Any]) -> None:
    staff, t = history["staff"], history["t"]
    paged = _all_pages(staff, {**history["window"], "limit": 1})
    stored = Disruption.objects.filter(effective_from__lt=t + timedelta(hours=4)).exclude(effective_to__lte=t)
    assert len(paged) == 3 and sorted(i["id"] for i in paged) == sorted(str(d.id) for d in stored)
    by_id = {str(d.id): d for d in stored}
    for item in paged:
        record = by_id[item["id"]]
        assert item["title"] == record.title
        assert item["effectiveFrom"].replace("Z", "+00:00") == record.effective_from.isoformat()


@pytest.mark.parametrize("hours", [0, -1])
def test_an_empty_or_reversed_window_is_refused(history: dict[str, Any], hours: int) -> None:
    t = history["t"]
    response = history["staff"].get(
        URL, {"periodFrom": t.isoformat(), "periodTo": (t + timedelta(hours=hours)).isoformat()}
    )
    # Existing rule of this list (FR-014, MET-12/18): an impossible period is a business-rule error.
    assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"


def test_only_staff_may_read_history(history: dict[str, Any]) -> None:
    assert APIClient().get(URL, history["window"]).status_code == 401
    create_user_credentials(email="fr104-pax@example.com", raw_password="pass-aaaa-1111", full_name="P",
                            role=RoleAssignment.Role.PASSENGER)  # fmt: skip
    passenger = APIClient()
    token = passenger.post("/api/core/v1/auth/login", {"email": "fr104-pax@example.com", "password": "pass-aaaa-1111"},
                           format="json").json()["accessToken"]  # fmt: skip
    passenger.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert passenger.get(URL, history["window"]).status_code == 403


def test_a_window_older_than_twelve_months_is_answered_with_a_retention_notice(history: dict[str, Any]) -> None:
    staff, now = history["staff"], timezone.now()
    old = staff.get(URL, {"periodFrom": (now - timedelta(days=400)).isoformat(), "periodTo": now.isoformat()})
    assert old.status_code == 200 and "A-09" in old["X-Retention-Notice"]
    assert len(old.json()["results"]) > 0  # what is retained is still returned
    recent = staff.get(URL, history["window"])
    assert recent.status_code == 200 and "X-Retention-Notice" not in recent
