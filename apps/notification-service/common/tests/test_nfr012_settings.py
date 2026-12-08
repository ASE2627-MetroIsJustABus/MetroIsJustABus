"""NFR-012: timeout settings and their defaults (.ai/sdd/specs/call-timeouts/design.md)."""

import pytest
from django.conf import LazySettings

import config.settings as base_settings
from config.env import Env

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-012")]

DEFAULTS = {
    "postgres_connect_timeout_seconds": 5,
    "rabbitmq_socket_timeout_seconds": 5.0,
    "rabbitmq_stack_timeout_seconds": 10.0,
    "rabbitmq_connection_attempts": 3,
    "rabbitmq_retry_delay_seconds": 2.0,
    "rabbitmq_heartbeat_seconds": 60,
    "rabbitmq_blocked_connection_timeout_seconds": 300.0,
    "http_connect_timeout_seconds": 1.0,
    "http_read_timeout_seconds": 3.0,
}


def _env(monkeypatch: pytest.MonkeyPatch) -> Env:
    """Env from the process environment only; `.env` files are never read in tests."""
    for name in DEFAULTS:
        monkeypatch.delenv(name.upper(), raising=False)
    return Env(_env_file=None)  # type: ignore[call-arg]


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _env(monkeypatch)
    assert {name: getattr(env, name) for name in DEFAULTS} == DEFAULTS


@pytest.mark.parametrize("name", list(DEFAULTS))
def test_each_value_is_configurable_through_its_environment_variable(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _env(monkeypatch)
    monkeypatch.setenv(name.upper(), "7")
    assert getattr(Env(_env_file=None), name) == 7  # type: ignore[call-arg]


def test_settings_expose_the_values_and_bound_the_database_connection() -> None:
    assert (
        base_settings.DATABASES["default"]["OPTIONS"]["connect_timeout"]
        == base_settings.env.postgres_connect_timeout_seconds
    )
    assert base_settings.RABBITMQ_CONNECTION_ATTEMPTS == base_settings.env.rabbitmq_connection_attempts
    assert base_settings.RABBITMQ_SOCKET_TIMEOUT_SECONDS == base_settings.env.rabbitmq_socket_timeout_seconds
    assert base_settings.HTTP_CONNECT_TIMEOUT_SECONDS == base_settings.env.http_connect_timeout_seconds
    assert base_settings.HTTP_READ_TIMEOUT_SECONDS == base_settings.env.http_read_timeout_seconds


def test_service_http_client_reads_its_timeouts_from_settings(settings: LazySettings) -> None:
    from common.http import ServiceHttpClient

    settings.HTTP_CONNECT_TIMEOUT_SECONDS = 0.7
    settings.HTTP_READ_TIMEOUT_SECONDS = 2.2
    timeout = ServiceHttpClient("http://core.test", "t")._client.timeout
    assert (timeout.connect, timeout.read) == (0.7, 2.2)
