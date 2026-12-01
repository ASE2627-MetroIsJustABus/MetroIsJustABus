import uuid
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from rest_framework.test import APIClient

from accounts.models import RoleAssignment
from accounts.services import create_user_credentials
from disruptions.exceptions import InvalidDisruptionPeriodError
from disruptions.models import Disruption
from disruptions.selectors import disruption_matches_impact, list_disruptions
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


def _login_staff() -> APIClient:
    email = f"staff-{uuid.uuid4().hex[:8]}@example.com"
    password = "secret-password-123"
    create_user_credentials(
        email=email,
        password=password,
        full_name="Staff User",
        contact_email=email,
        role=RoleAssignment.Role.STAFF,
    )
    client = APIClient()
    response = client.post(LOGIN_URL, {"email": email, "password": password}, format="json")
    assert response.status_code == 200
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['accessToken']}")
    return authed


@pytest.mark.django_db
@pytest.mark.req("FR-091")
def test_disruption_single_entity_and_period_scopes_exclude_unrelated_targets() -> None:
    staff = _login_staff()
    visitor = APIClient()

    line_a = Line.objects.create(code="L91A", name="Line 91A")
    line_b = Line.objects.create(code="L91B", name="Line 91B")
    stop_a = Stop.objects.create(code="S91A", name="Stop 91A")
    stop_b = Stop.objects.create(code="S91B", name="Stop 91B")
    stop_other = Stop.objects.create(code="S91X", name="Stop Other")
    trip_1 = uuid.uuid4()
    trip_2 = uuid.uuid4()
    trip_other = uuid.uuid4()

    start = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    end = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    start_iso = "2026-12-05T10:00:00Z"
    end_iso = "2026-12-05T12:00:00Z"

    line_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DELAY",
            "title": "Whole line slow order",
            "delayMinutes": 10,
            "effectiveFrom": start_iso,
            "effectiveTo": end_iso,
            "scope": {"lineIds": [str(line_a.id)]},
        },
        format="json",
    )
    assert line_resp.status_code == 201
    line_disruption_id = line_resp.json()["id"]

    stop_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DIVERSION",
            "title": "Stops closed for paving",
            "effectiveFrom": start_iso,
            "effectiveTo": end_iso,
            "scope": {"stopIds": [str(stop_a.id), str(stop_b.id)]},
        },
        format="json",
    )
    assert stop_resp.status_code == 201
    stop_disruption_id = stop_resp.json()["id"]

    trip_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "CANCELLATION",
            "title": "Selected trips cancelled",
            "effectiveFrom": start_iso,
            "effectiveTo": end_iso,
            "scope": {"tripIds": [str(trip_1), str(trip_2)]},
        },
        format="json",
    )
    assert trip_resp.status_code == 201
    trip_disruption_id = trip_resp.json()["id"]

    period_resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "OTHER",
            "title": "Network maintenance operating window",
            "effectiveFrom": start_iso,
            "effectiveTo": end_iso,
        },
        format="json",
    )
    assert period_resp.status_code == 201
    period_body = period_resp.json()
    period_disruption_id = period_body["id"]
    assert period_body["scope"] == {"lineIds": [], "stopIds": [], "tripIds": [], "lines": [], "stops": []}

    inside_iso = "2026-12-05T11:00:00Z"
    outside_iso = "2026-12-05T12:00:00Z"

    # Inside operating period: entity-scoped matches targeted entities + network-wide period disruption.
    by_line_a = visitor.get(PASSENGER_DISRUPTIONS_URL, {"lineId": str(line_a.id), "at": inside_iso})
    assert {item["id"] for item in by_line_a.json()["results"]} == {line_disruption_id, period_disruption_id}

    by_stop_b = visitor.get(PASSENGER_DISRUPTIONS_URL, {"stopId": str(stop_b.id), "at": inside_iso})
    assert {item["id"] for item in by_stop_b.json()["results"]} == {stop_disruption_id, period_disruption_id}

    by_trip_2 = visitor.get(PASSENGER_DISRUPTIONS_URL, {"tripId": str(trip_2), "at": inside_iso})
    assert {item["id"] for item in by_trip_2.json()["results"]} == {trip_disruption_id, period_disruption_id}

    # Unrelated entities inside operating period exclude all entity-scoped disruptions.
    by_line_b = visitor.get(PASSENGER_DISRUPTIONS_URL, {"lineId": str(line_b.id), "at": inside_iso})
    assert [item["id"] for item in by_line_b.json()["results"]] == [period_disruption_id]

    by_stop_other = visitor.get(PASSENGER_DISRUPTIONS_URL, {"stopId": str(stop_other.id), "at": inside_iso})
    assert [item["id"] for item in by_stop_other.json()["results"]] == [period_disruption_id]

    by_trip_other = visitor.get(PASSENGER_DISRUPTIONS_URL, {"tripId": str(trip_other), "at": inside_iso})
    assert [item["id"] for item in by_trip_other.json()["results"]] == [period_disruption_id]

    # At or after effectiveTo: period-only and entity-scoped disruptions are all excluded.
    at_end = visitor.get(PASSENGER_DISRUPTIONS_URL, {"lineId": str(line_a.id), "at": outside_iso})
    assert at_end.json()["results"] == []

    # Domain matcher agrees cleanly on individual scopes and exclusions.
    line_obj = Disruption.objects.prefetch_related("scopes").get(id=line_disruption_id)
    period_obj = Disruption.objects.prefetch_related("scopes").get(id=period_disruption_id)
    assert disruption_matches_impact(line_obj, line_id=line_a.id, at=start) is True
    assert disruption_matches_impact(line_obj, line_id=line_b.id, at=start) is False
    assert disruption_matches_impact(line_obj, stop_id=stop_a.id, at=start) is False
    assert disruption_matches_impact(period_obj, line_id=line_b.id, at=start) is True
    assert disruption_matches_impact(period_obj, line_id=line_b.id, at=end) is False


@pytest.mark.django_db
@pytest.mark.req("FR-091")
def test_combined_line_stop_trip_and_period_union_intersection_boundaries() -> None:
    staff = _login_staff()
    visitor = APIClient()

    line_hit = Line.objects.create(code="LHIT", name="Impacted Line")
    line_miss = Line.objects.create(code="LMIS", name="Unrelated Line")
    stop_hit = Stop.objects.create(code="SHIT", name="Impacted Stop")
    stop_miss = Stop.objects.create(code="SMIS", name="Unrelated Stop")
    trip_hit = uuid.uuid4()
    trip_miss = uuid.uuid4()

    window_start = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)
    window_end = datetime(2026, 12, 6, 11, 0, tzinfo=UTC)

    resp = staff.post(
        STAFF_DISRUPTIONS_URL,
        {
            "type": "DIVERSION",
            "title": "Combined event corridor disruption",
            "effectiveFrom": "2026-12-06T08:00:00Z",
            "effectiveTo": "2026-12-06T11:00:00Z",
            "scope": {
                "lineIds": [str(line_hit.id)],
                "stopIds": [str(stop_hit.id)],
                "tripIds": [str(trip_hit)],
            },
        },
        format="json",
    )
    assert resp.status_code == 201
    combo_id = resp.json()["id"]
    combo = Disruption.objects.prefetch_related("scopes").get(id=combo_id)

    # Entity union with mixed context: hitting any of (line, stop, trip) matches inside [08:00, 11:00).
    for params in (
        {"lineId": str(line_hit.id), "at": "2026-12-06T08:00:00Z"},
        {"stopId": str(stop_hit.id), "at": "2026-12-06T10:59:59Z"},
        {"tripId": str(trip_hit), "at": "2026-12-06T09:30:00Z"},
        {
            "lineId": str(line_hit.id),
            "stopId": str(stop_miss.id),
            "tripId": str(trip_miss),
            "at": "2026-12-06T09:30:00Z",
        },
        {
            "lineId": str(line_miss.id),
            "stopId": str(stop_hit.id),
            "tripId": str(trip_miss),
            "at": "2026-12-06T09:30:00Z",
        },
    ):
        found = visitor.get(PASSENGER_DISRUPTIONS_URL, params)
        assert found.status_code == 200
        assert [item["id"] for item in found.json()["results"]] == [combo_id]

    # Intersection fails when all requested entities miss, even inside the active window.
    miss_entities = visitor.get(
        PASSENGER_DISRUPTIONS_URL,
        {
            "lineId": str(line_miss.id),
            "stopId": str(stop_miss.id),
            "tripId": str(trip_miss),
            "at": "2026-12-06T09:30:00Z",
        },
    )
    assert miss_entities.json()["results"] == []

    # Half-open time boundary [08:00, 11:00): start inclusive, end exclusive.
    assert disruption_matches_impact(combo, line_id=line_hit.id, at=window_start - timedelta(seconds=1)) is False
    assert disruption_matches_impact(combo, line_id=line_hit.id, at=window_start) is True
    assert disruption_matches_impact(combo, stop_id=stop_hit.id, at=window_end - timedelta(seconds=1)) is True
    assert disruption_matches_impact(combo, line_id=line_hit.id, at=window_end) is False

    # Boundary-adjacent windows [06:00, 08:00) and [11:00, 13:00) do not overlap [08:00, 11:00).
    for disjoint_params in (
        {"lineId": str(line_hit.id), "periodFrom": "2026-12-06T06:00:00Z", "periodTo": "2026-12-06T08:00:00Z"},
        {"stopId": str(stop_hit.id), "periodFrom": "2026-12-06T11:00:00Z", "periodTo": "2026-12-06T13:00:00Z"},
        {"tripId": str(trip_hit), "at": "2026-12-06T11:00:00Z"},
    ):
        res = visitor.get(PASSENGER_DISRUPTIONS_URL, disjoint_params)
        assert res.status_code == 200
        assert res.json()["results"] == []

    # Partial overlap [10:30, 12:00) intersects [08:00, 11:00) when an entity matches.
    overlap = visitor.get(
        PASSENGER_DISRUPTIONS_URL,
        {"stopId": str(stop_hit.id), "periodFrom": "2026-12-06T10:30:00Z", "periodTo": "2026-12-06T12:00:00Z"},
    )
    assert [item["id"] for item in overlap.json()["results"]] == [combo_id]


@pytest.mark.django_db
@pytest.mark.req("FR-091")
def test_open_ended_period_closed_status_and_period_query_validation() -> None:
    staff = _login_staff()
    visitor = APIClient()
    line = Line.objects.create(code="LOPEN", name="Open Ended Line")

    start = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    clock = _FixedClock(start)
    open_ended = register_disruption(
        author_id=uuid.uuid4(),
        disruption_type=Disruption.DisruptionType.DELAY,
        title="Open ended delay",
        delay_minutes=12,
        effective_from=start,
        line_ids=[line.id],
        clock=clock,
    )

    assert disruption_matches_impact(open_ended, line_id=line.id, at=start - timedelta(minutes=1)) is False
    assert disruption_matches_impact(open_ended, line_id=line.id, at=start) is True
    assert disruption_matches_impact(open_ended, line_id=line.id, at=start + timedelta(days=30)) is True

    # Closed disruptions do not impact matching unless include_closed=True.
    Disruption.objects.filter(id=open_ended.id).update(status=Disruption.Status.CLOSED)
    closed_obj = Disruption.objects.prefetch_related("scopes").get(id=open_ended.id)
    assert disruption_matches_impact(closed_obj, line_id=line.id, at=start) is False
    assert disruption_matches_impact(closed_obj, line_id=line.id, at=start, include_closed=True) is True

    # Invalid period query combinations return 422 INVALID_DISRUPTION_PERIOD.
    for client in (visitor, staff):
        url = PASSENGER_DISRUPTIONS_URL if client is visitor else STAFF_DISRUPTIONS_URL
        reversed_period = client.get(
            url,
            {"periodFrom": "2026-12-07T12:00:00Z", "periodTo": "2026-12-07T12:00:00Z"},
        )
        assert reversed_period.status_code == 422
        assert reversed_period.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"

        mixed_params = client.get(
            url,
            {"at": "2026-12-07T10:00:00Z", "periodFrom": "2026-12-07T09:00:00Z"},
        )
        assert mixed_params.status_code == 422
        assert mixed_params.json()["error"]["code"] == "INVALID_DISRUPTION_PERIOD"

    # Naive timestamps passed programmatically raise InvalidDisruptionPeriodError.
    with pytest.raises(InvalidDisruptionPeriodError):
        list_disruptions(include_closed=False, at=datetime(2026, 12, 7, 10, 0))

    # OpenAPI schema documents time-window query parameters on disruption list endpoints.
    schema = yaml.safe_load(visitor.get("/api/core/v1/schema").content)
    passenger_params = {p["name"] for p in schema["paths"][PASSENGER_DISRUPTIONS_URL]["get"]["parameters"]}
    staff_params = {p["name"] for p in schema["paths"][STAFF_DISRUPTIONS_URL]["get"]["parameters"]}
    assert {"lineId", "stopId", "tripId", "at", "periodFrom", "periodTo"} <= passenger_params
    assert {"lineId", "stopId", "tripId", "at", "periodFrom", "periodTo"} <= staff_params
