"""FR-008: visitors search lines and stops by name or identifier (code) through `q` on the public list routes."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from network.models import Line, NetworkStatus, Stop

pytestmark = [pytest.mark.django_db, pytest.mark.req("FR-008")]
API = "/api/core/v1"


@pytest.fixture
def network() -> None:
    Line.objects.create(code="L1", name="University - Central Station")
    Line.objects.create(code="L12", name="Hospital Express")
    Line.objects.create(code="X9", name="Riverside Loop")
    Line.objects.create(code="OLD", name="Central Station Retired", status=NetworkStatus.INACTIVE)
    Stop.objects.create(code="S-CEN", name="Central Station")
    Stop.objects.create(code="S-HOS", name="Regional Hospital")
    Stop.objects.create(code="CAMP", name="Campus Gate")


def codes(path: str, q: str) -> list[str]:
    response = APIClient().get(f"{API}/{path}", {"q": q})
    assert response.status_code == 200, response.content
    return sorted(item["code"] for item in response.json()["results"])


def test_lines_by_name_and_by_code_case_insensitive(network: None) -> None:
    assert codes("lines", "central") == ["L1"]  # name contains; the inactive line stays hidden
    assert codes("lines", "EXPRESS") == ["L12"]
    assert codes("lines", "l1") == ["L1", "L12"]  # code starts with
    assert codes("lines", "x9") == ["X9"]


def test_stops_by_name_and_by_code_case_insensitive(network: None) -> None:
    assert codes("stops", "hospital") == ["S-HOS"]
    assert codes("stops", "s-") == ["S-CEN", "S-HOS"]
    assert codes("stops", "camp") == ["CAMP"]  # code and name both match: listed once


def test_a_query_with_no_match_returns_an_empty_list(network: None) -> None:
    assert codes("lines", "zzzz") == []
    assert codes("stops", "zzzz") == []


def test_without_q_the_lists_are_unchanged(network: None) -> None:
    assert len(APIClient().get(f"{API}/lines").json()["results"]) == 3
    assert len(APIClient().get(f"{API}/stops").json()["results"]) == 3


@pytest.mark.parametrize("q", ["a", " ", "x" * 101])
def test_too_short_or_too_long_q_is_a_400_in_the_standard_shape(network: None, q: str) -> None:
    for path in ("lines", "stops"):
        response = APIClient().get(f"{API}/{path}", {"q": q})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_search_combines_with_pagination(network: None) -> None:
    page = APIClient().get(f"{API}/lines", {"q": "l1", "limit": 1}).json()
    assert len(page["results"]) == 1 and page["next"]


def test_query_count_does_not_grow_with_the_results() -> None:
    def count(n: int) -> int:
        Line.objects.all().delete()
        for i in range(n):
            Line.objects.create(code=f"Q{i:03d}", name=f"Query line {i}")
        with CaptureQueriesContext(connection) as queries:
            assert APIClient().get(f"{API}/lines", {"q": "query"}).status_code == 200
        return len(queries)

    assert count(2) == count(20)
