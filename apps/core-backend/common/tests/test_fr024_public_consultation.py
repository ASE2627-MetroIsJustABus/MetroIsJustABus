"""FR-024: every core route the web app's consultation screens use answers an anonymous visitor (no account).

The NFR-050 inventory (test_nfr050_endpoint_inventory.py) proves these routes are classified public and that every
other route rejects a visitor; this test calls exactly the routes and parameters apps/web/src/ConsultationViews.tsx
uses, with data, and checks that an account route still needs a session.
"""

import pytest
from rest_framework.test import APIClient

from network.models import Line, PatternStop, RoutePattern, Stop

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-024", "FR-001", "FR-002", "FR-003", "FR-005", "FR-010")]
API = "/api/core/v1"


@pytest.fixture
def network() -> tuple[Line, list[Stop]]:
    stops = [Stop.objects.create(code=f"V-{i}", name=f"Visitor stop {i}") for i in range(3)]
    line = Line.objects.create(code="V1", name="Visitor line")
    pattern = RoutePattern.objects.create(
        line=line, direction_label="Outbound", revision=1, status=RoutePattern.Status.PUBLISHED
    )
    for position, stop in enumerate(stops, start=1):
        PatternStop.objects.create(pattern=pattern, position=position, stop=stop)
    return line, stops


def test_every_consultation_route_of_the_web_app_answers_a_visitor(network: tuple[Line, list[Stop]]) -> None:
    line, stops = network
    visitor = APIClient()  # no credentials, no session
    calls = {
        "lines": (f"{API}/lines", {"limit": 200}),
        "line stops": (f"{API}/lines/{line.id}/stops", {}),
        "stops": (f"{API}/stops", {"limit": 200}),
        "stop lines": (f"{API}/stops/{stops[1].id}/lines", {}),
        "departures": (
            f"{API}/stops/{stops[1].id}/departures",
            {"serviceDate": "2026-12-10", "fromTime": "08:00", "toTime": "10:00"},
        ),
        "active disruptions": (f"{API}/disruptions", {"status": "ACTIVE", "limit": 200}),
        "planned disruptions": (f"{API}/disruptions", {"status": "PLANNED", "limit": 200}),
    }
    statuses = {name: visitor.get(path, query).status_code for name, (path, query) in calls.items()}
    assert statuses == dict.fromkeys(calls, 200)

    ordered = visitor.get(f"{API}/lines/{line.id}/stops").json()
    assert [s["code"] for s in ordered["patterns"][0]["stops"]] == ["V-0", "V-1", "V-2"]
    assert any(item["code"] == "V1" for item in visitor.get(f"{API}/stops/{stops[1].id}/lines").json()["lines"])


def test_account_routes_still_need_a_session() -> None:
    response = APIClient().get(f"{API}/auth/session")
    assert response.status_code == 401


@pytest.mark.req("FR-009")
def test_the_trip_route_used_by_the_web_answers_a_visitor() -> None:
    from datetime import date, time

    from schedules.tests.test_disruption_adjusted_schedules import _setup_published_corridor

    _, _, trips = _setup_published_corridor(
        line_code="V9",
        stop_codes=["V9-1", "V9-2"],
        service_date=date(2026, 12, 10),
        trips_spec=[("V9-T", time(8, 0), [0, 5])],
    )
    response = APIClient().get(f"{API}/trips/{trips['V9-T'].id}", {"serviceDate": "2026-12-10"})
    assert response.status_code == 200
