"""NFR-053 validator group authentication: rejection happens before any business write."""

import uuid
from collections.abc import Callable

import pytest
from django.conf import LazySettings
from rest_framework.test import APIClient

from tickets.models import ValidationAttempt

pytestmark = [pytest.mark.req("NFR-053"), pytest.mark.django_db]
PATH = "/api/ticketing/v1/validations"


@pytest.mark.parametrize("header", [None, "Basic invalid", "Bearer ", "Bearer invalid", "Bearer non-ascii-\u00e9"])
def test_validator_auth_rejects_before_business_logic(
    settings: LazySettings, header: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    settings.VALIDATOR_TOKEN = "validator-group"
    client = APIClient()
    if header is not None:
        client.credentials(HTTP_AUTHORIZATION=header)
    response = client.post(PATH, {}, format="json")
    assert response.status_code == 401
    assert not ValidationAttempt.objects.exists()
    assert "validator-group" not in str(response.data)
    assert "validator-group" not in caplog.text
    if header and header.startswith("Bearer ") and len(header) > 7:
        assert header[7:] not in str(response.data)
        assert header[7:] not in caplog.text


@pytest.mark.parametrize("role", ["passenger", "staff"])
def test_valid_human_token_is_not_validator(
    api_client_for: Callable[[uuid.UUID, str], APIClient], settings: LazySettings, role: str
) -> None:
    settings.VALIDATOR_TOKEN = "validator-group"
    response = api_client_for(uuid.uuid4(), role).post(PATH, {}, format="json")
    assert response.status_code == 401
    assert not ValidationAttempt.objects.exists()


def test_unconfigured_validator_server_fails_closed(settings: LazySettings) -> None:
    settings.VALIDATOR_TOKEN = ""
    response = APIClient().post(PATH, {}, format="json", HTTP_AUTHORIZATION="Bearer ")
    assert response.status_code == 401
    assert not ValidationAttempt.objects.exists()
