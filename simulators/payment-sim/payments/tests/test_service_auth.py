"""NFR-053: only the configured non-empty payment group credential can mutate payments."""

import uuid
from pathlib import Path

import pytest
from django.conf import LazySettings
from rest_framework.test import APIClient

from payments.models import Payment

pytestmark = [pytest.mark.req("NFR-053"), pytest.mark.django_db]
PATH = "/api/payment-sim/v1/payments"


def test_required_token_file_rejects_empty_configuration(tmp_path: Path) -> None:
    from config.env import read_service_token

    generated = tmp_path / "empty-generated-token"
    generated.write_text("\n")
    with pytest.raises(ValueError, match="SERVICE_TOKEN_FILE"):
        read_service_token(generated)


@pytest.mark.parametrize(
    "header",
    [None, "Basic invalid", "Bearer", "Bearer ", "Bearer wrong", "Bearer non-ascii-\u00e9", "Bearer configured extra"],
)
def test_rejected_credentials_have_no_effect(
    settings: LazySettings, header: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    settings.SERVICE_TOKEN = "configured"
    client = APIClient()
    if header is not None:
        client.credentials(HTTP_AUTHORIZATION=header)
    response = client.post(
        PATH,
        {"amountCents": 150, "currency": "EUR", "paymentMethodToken": "sim_approve"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 401
    assert Payment.objects.count() == 0
    assert "configured" not in str(response.data)
    assert "configured" not in caplog.text
    if header and header.startswith("Bearer ") and len(header) > 7:
        assert header[7:] not in str(response.data)
        assert header[7:] not in caplog.text


def test_empty_server_token_never_authenticates(settings: LazySettings) -> None:
    settings.SERVICE_TOKEN = ""
    response = APIClient().post(PATH, {}, format="json", HTTP_AUTHORIZATION="Bearer ")
    assert response.status_code == 401
    assert not Payment.objects.exists()


def test_authorised_group_can_create_and_inspect(settings: LazySettings) -> None:
    settings.SERVICE_TOKEN = "configured"
    key = uuid.uuid4()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer configured")
    response = client.post(
        PATH,
        {"amountCents": 150, "currency": "EUR", "paymentMethodToken": "sim_approve"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(key),
    )
    assert response.status_code == 200 and response.data["status"] == "APPROVED"
    assert client.get(f"{PATH}/{key}").status_code == 200
    assert Payment.objects.count() == 1
