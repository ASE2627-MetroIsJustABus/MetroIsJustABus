"""FR-014: visitors list currently active disruptions, filterable by line, stop and period, combinable.

`match=any` (the default) keeps FR-091's union of entity filters; `match=all` requires every given line/stop/trip in
the disruption's scope (MET-18, user decision 2026-12-10). Status, period and type always AND with them.
"""

from datetime import timedelta
from typing import Any  # Any: JSON response items

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from disruptions.tests.test_disruption_scopes import _login_staff
from network.models import Line, Stop

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-014")]
URL = "/api/core/v1/disruptions"


@pytest.fixture
def world() -> dict[str, Any]:
    staff = _login_staff()
    now = timezone.now().replace(microsecond=0)
    l1, l2 = Line.objects.create(code="F1", name="Line one"), Line.objects.create(code="F2", name="Line two")
    s1, s2 = Stop.objects.create(code="FS1", name="Stop one"), Stop.objects.create(code="FS2", name="Stop two")

    def make(title: str, scope: dict[str, list[str]], start: timedelta, end: timedelta | None) -> None:
        body: dict[str, Any] = {"type": "OTHER", "title": title, "scope": scope,
                                "effectiveFrom": (now + start).isoformat(),
                                "effectiveTo": (now + end).isoformat() if end is not None else None}  # fmt: skip
        assert staff.post("/api/core/v1/staff/disruptions", body, format="json").status_code == 201, title

    make("line1 active", {"lineIds": [str(l1.id)]}, -timedelta(hours=1), timedelta(hours=2))
    make("stop1 active open-ended", {"stopIds": [str(s1.id)]}, -timedelta(hours=1), None)
    make(
        "line1+stop1 active",
        {"lineIds": [str(l1.id)], "stopIds": [str(s1.id)]},
        -timedelta(hours=1),
        timedelta(hours=2),
    )
    make("line2 active", {"lineIds": [str(l2.id)]}, -timedelta(hours=1), timedelta(hours=2))
    make("line1 planned", {"lineIds": [str(l1.id)]}, timedelta(days=2), timedelta(days=3))
    make("line1 ended", {"lineIds": [str(l1.id)]}, -timedelta(days=3), -timedelta(days=2))
    make("stop2 active", {"stopIds": [str(s2.id)]}, -timedelta(minutes=5), timedelta(minutes=55))
    return {"now": now, "l1": str(l1.id), "l2": str(l2.id), "s1": str(s1.id), "s2": str(s2.id)}


def titles(**params: Any) -> list[str]:
    response = APIClient().get(URL, params)  # anonymous visitor
    assert response.status_code == 200, response.content
    return sorted(item["title"] for item in response.json()["results"])


ALL_ACTIVE = ["line1 active", "line1+stop1 active", "line2 active", "stop1 active open-ended", "stop2 active"]


def test_active_excludes_ended_and_planned(world: dict[str, Any]) -> None:
    assert titles(status="ACTIVE") == ALL_ACTIVE
    assert titles(status="PLANNED") == ["line1 planned"]


def test_each_filter_alone(world: dict[str, Any]) -> None:
    assert titles(status="ACTIVE", lineId=world["l1"]) == ["line1 active", "line1+stop1 active"]
    assert titles(status="ACTIVE", stopId=world["s1"]) == ["line1+stop1 active", "stop1 active open-ended"]
    soon = world["now"] + timedelta(days=2, hours=12)
    assert titles(periodFrom=soon.isoformat(), periodTo=(soon + timedelta(hours=1)).isoformat()) == [
        "line1 planned",
        "stop1 active open-ended",  # open-ended: still in effect then
    ]


def test_combined_filters_and_together_with_match_all(world: dict[str, Any]) -> None:
    both = {"status": "ACTIVE", "lineId": world["l1"], "stopId": world["s1"]}
    assert titles(**both, match="all") == ["line1+stop1 active"]
    # The default keeps FR-091's union: affecting the line OR the stop.
    assert titles(**both) == ["line1 active", "line1+stop1 active", "stop1 active open-ended"]
    # Entity AND period AND status: line1 within the next hour, active.
    hour = {"periodFrom": world["now"].isoformat(), "periodTo": (world["now"] + timedelta(hours=1)).isoformat()}
    assert titles(lineId=world["l1"], match="all", **hour) == ["line1 active", "line1+stop1 active"]
    assert titles(lineId=world["l2"], stopId=world["s1"], match="all", **hour) == []


def test_period_boundaries_touching_and_open_ended(world: dict[str, Any]) -> None:
    now = world["now"]
    ended_from, ended_to = now - timedelta(days=3), now - timedelta(days=2)
    # A window that ends exactly when the disruption starts, or starts exactly when it ends, does not overlap.
    assert "line1 ended" not in titles(
        periodFrom=(ended_from - timedelta(hours=1)).isoformat(), periodTo=ended_from.isoformat()
    )
    assert "line1 ended" not in titles(
        periodFrom=ended_to.isoformat(), periodTo=(ended_to + timedelta(hours=1)).isoformat()
    )
    assert "line1 ended" in titles(
        periodFrom=(ended_to - timedelta(seconds=1)).isoformat(), periodTo=ended_to.isoformat()
    )
    far = now + timedelta(days=365)
    assert titles(periodFrom=far.isoformat()) == ["stop1 active open-ended"]


@pytest.mark.parametrize(
    "params",
    [
        {"lineId": "not-a-uuid"},
        {"stopId": "123"},
        {"match": "some"},
        {"status": "NOW"},
        {"periodFrom": "yesterday"},
    ],
)
def test_invalid_parameters_are_a_400_in_the_standard_shape(world: dict[str, Any], params: dict[str, str]) -> None:
    response = APIClient().get(URL, params)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert set(response.json()["error"]) == {"code", "message", "correlationId"}


def test_a_reversed_period_is_a_business_rule_error(world: dict[str, Any]) -> None:
    """Well-formed but impossible window: 422 per conventions.md ("422 business rule"), as before MET-18."""
    response = APIClient().get(URL, {"periodFrom": "2026-12-10T10:00:00Z", "periodTo": "2026-12-10T09:00:00Z"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"
