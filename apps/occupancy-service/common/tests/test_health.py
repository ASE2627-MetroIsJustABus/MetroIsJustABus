import pytest
from rest_framework.test import APIClient

pytestmark = [pytest.mark.unit]


@pytest.mark.req("NFR-071")
def test_health_live_returns_ok() -> None:
    response = APIClient().get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "X-Correlation-Id" in response


@pytest.mark.django_db
@pytest.mark.req("NFR-071")
def test_health_ready_returns_ok_with_db() -> None:
    response = APIClient().get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
