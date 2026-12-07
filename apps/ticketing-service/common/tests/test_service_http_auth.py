"""NFR-053 credential confinement for the actual outbound payment transport."""

import httpx
import pytest

from common.http import ServiceHttpClient

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-053")]


@pytest.mark.parametrize("token", ["", " ", "bad token"])
def test_missing_or_malformed_client_credential_fails_closed(token: str) -> None:
    with pytest.raises(ValueError, match="credential"):
        ServiceHttpClient("http://payment-sim:8000", token)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://provider.invalid",
        "http://user:password@provider.invalid",
        "http://provider.invalid?token=value",
        "http://provider.invalid#fragment",
    ],
)
def test_invalid_destination_configuration_is_rejected(url: str) -> None:
    with pytest.raises(ValueError, match="destination"):
        ServiceHttpClient(url, "configured")


@pytest.mark.parametrize(
    "path", ["http://outside.invalid/pay", "//outside.invalid/pay", "https://payment-sim:8000/pay"]
)
def test_credential_cannot_escape_configured_origin(path: str) -> None:
    calls = []
    client = ServiceHttpClient(
        "http://payment-sim:8000",
        "configured",
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200)),
    )
    with pytest.raises(ValueError, match="relative"):
        client.post_json(path, json={})
    assert not calls


def test_caller_cannot_override_service_identity() -> None:
    client = ServiceHttpClient(
        "http://payment-sim:8000",
        "configured",
        transport=httpx.MockTransport(lambda r: pytest.fail("must reject before transport")),
    )
    with pytest.raises(ValueError, match="Authorization"):
        client.post_json("/payments", json={}, headers={"authorization": "Bearer passenger"})


def test_actual_client_does_not_follow_redirect_with_credential() -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(307, headers={"Location": "http://outside.invalid/pay"})

    client = ServiceHttpClient("http://payment-sim:8000", "configured", transport=httpx.MockTransport(handle))
    assert client.post_json("/payments", json={}).status_code == 307
    assert len(calls) == 1 and calls[0].url.host == "payment-sim"
    assert calls[0].headers["Authorization"] == "Bearer configured"
