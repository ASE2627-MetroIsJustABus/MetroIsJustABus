"""FR-009: the details of one scheduled trip on a service date, consistent with the departure board (FR-005, FR-011)."""

import uuid
from datetime import UTC, date, datetime, time

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from disruptions.models import Disruption
from disruptions.services import register_disruption
from schedules.tests.test_disruption_adjusted_schedules import _setup_published_corridor, _timing_snapshot

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-009")]
DAY = date(2026, 12, 10)  # a Thursday


@pytest.fixture
def corridor() -> dict:
    line, stops, trips = _setup_published_corridor(
        line_code="L-FR09",
        stop_codes=["S09-1", "S09-2", "S09-3"],
        service_date=DAY,
        trips_spec=[("T-ONTIME", time(8, 0), [0, 10, 25]), ("T-LATE", time(8, 30), [0, 10, 25])],
    )
    register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY.value,
        title="Roadworks delay",
        delay_minutes=7,
        effective_from=datetime(2026, 12, 10, 7, 0, tzinfo=UTC),
        effective_to=datetime(2026, 12, 10, 11, 0, tzinfo=UTC),
        trip_ids=[trips["T-LATE"].id],
    )
    return {"line": line, "stops": stops, "trips": trips}


def detail(trip_id: object, service_date: str = DAY.isoformat()):
    return APIClient().get(f"/api/core/v1/trips/{trip_id}", {"serviceDate": service_date})


def test_a_visitor_sees_line_direction_stop_times_and_status(corridor: dict) -> None:
    response = detail(corridor["trips"]["T-ONTIME"].id)
    assert response.status_code == 200
    body = response.json()
    assert (body["lineCode"], body["lineName"], body["serviceDate"]) == ("L-FR09", "Line L-FR09", "2026-12-10")
    assert (body["publicIdentifier"], body["directionLabel"]) == ("T-ONTIME", "Corridor")
    assert (body["operationalStatus"], body["delayMinutes"], body["disruptions"]) == ("ON_TIME", None, [])
    assert [(s["stopCode"], s["departureTime"]) for s in body["stopTimes"]] == [
        ("S09-1", "08:00:00"),
        ("S09-2", "08:10:00"),
        ("S09-3", "08:25:00"),
    ]


def test_a_delayed_trip_shows_delay_disruption_and_expected_times(corridor: dict) -> None:
    body = detail(corridor["trips"]["T-LATE"].id).json()
    assert (body["operationalStatus"], body["delayMinutes"]) == ("DELAYED", 7)
    assert [d["title"] for d in body["disruptions"]] == ["Roadworks delay"]
    assert [s["expectedDepartureTime"] for s in body["stopTimes"]] == ["08:37:00", "08:47:00", "09:02:00"]


def test_status_delay_and_times_match_the_departure_board_for_the_same_trip_and_date(corridor: dict) -> None:
    stop = corridor["stops"][1]
    board = APIClient().get(f"/api/core/v1/stops/{stop.id}/departures", {"serviceDate": DAY.isoformat()}).json()
    for public_id in ("T-ONTIME", "T-LATE"):
        trip = corridor["trips"][public_id]
        row = next(d for d in board["departures"] if d["tripId"] == str(trip.id))
        body = detail(trip.id).json()
        at_stop = next(s for s in body["stopTimes"] if s["stopId"] == str(stop.id))
        assert (body["operationalStatus"], body["delayMinutes"]) == (row["operationalStatus"], row["delayMinutes"])
        assert _timing_snapshot(at_stop) == _timing_snapshot(row)
        assert [d["id"] for d in body["disruptions"]] == [d["id"] for d in row["disruptions"]]


def test_unknown_trip_or_a_date_it_does_not_run_is_404(corridor: dict) -> None:
    assert detail(uuid.uuid4()).status_code == 404
    other_day = detail(corridor["trips"]["T-ONTIME"].id, "2026-12-11")  # outside the schedule and its weekday
    assert other_day.status_code == 404 and other_day.json()["error"]["code"] == "NOT_FOUND"


def test_a_bad_service_date_is_400(corridor: dict) -> None:
    response = detail(corridor["trips"]["T-ONTIME"].id, "10-12-2026")
    assert response.status_code == 400 and response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_query_count_does_not_depend_on_the_number_of_stops() -> None:
    def count(n: int) -> int:
        _, _, trips = _setup_published_corridor(
            line_code=f"L-Q{n}", stop_codes=[f"Q{n}-{i}" for i in range(n)], service_date=DAY,
            trips_spec=[("T", time(9, 0), [i * 5 for i in range(n)])],
        )  # fmt: skip
        with CaptureQueriesContext(connection) as queries:
            assert detail(trips["T"].id).status_code == 200
        return len(queries)

    assert count(3) == count(12)
