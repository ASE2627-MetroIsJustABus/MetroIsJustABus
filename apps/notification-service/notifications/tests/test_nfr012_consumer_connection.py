"""NFR-012: the notification consumer's RabbitMQ connection is bounded; a lost connection exits non-zero, no ack.

Design: .ai/sdd/specs/call-timeouts/design.md, call #4.
"""

import socket
from typing import Any

import pika
import pika.exceptions
import pytest
from django.conf import LazySettings
from django.core.management import call_command
from django.core.management.base import CommandError

from notifications.events import consumer as consumer_module
from notifications.events.consumer import NotificationEventConsumer, connection_parameters
from notifications.management.commands.consume_events import Command


@pytest.fixture(autouse=True)
def _broker_credentials(settings: Any) -> None:
    """NFR-053 requires explicit non-guest broker credentials; these tests are about an unavailable broker."""
    settings.RABBITMQ_USER = "nfr012-test"
    settings.RABBITMQ_PASSWORD = "nfr012-test-password"  # gitleaks:allow


pytestmark = [pytest.mark.req("NFR-012")]


class _LostConnectionChannel:
    """Accepts topology declarations, then loses the connection while consuming; records acknowledgements."""

    def __init__(self) -> None:
        self.is_closed = False
        self.acks: list[Any] = []
        self.nacks: list[Any] = []

    def basic_ack(self, **kwargs: Any) -> None:
        self.acks.append(kwargs)

    def basic_nack(self, **kwargs: Any) -> None:
        self.nacks.append(kwargs)

    def start_consuming(self) -> None:
        raise pika.exceptions.StreamLostError("Transport indicated EOF (injected)")

    def __getattr__(self, name: str) -> Any:  # exchange_declare, queue_declare, queue_bind, basic_qos, ...
        return lambda *args, **kwargs: None


class _ClosedConnection:
    is_closed = True  # the broker connection is gone

    def close(self) -> None: ...


@pytest.mark.unit
def test_connection_parameters_come_from_settings_with_the_agreed_defaults() -> None:
    parameters = connection_parameters(host="broker", port=5672, user="u", password="p")

    assert parameters.socket_timeout == 5.0
    assert parameters.stack_timeout == 10.0
    assert parameters.connection_attempts == 3
    assert parameters.retry_delay == 2.0
    assert parameters.heartbeat == 60
    assert parameters.blocked_connection_timeout == 300.0


@pytest.mark.unit
def test_changed_settings_reach_pika(settings: LazySettings) -> None:
    settings.RABBITMQ_CONNECTION_ATTEMPTS = 7
    settings.RABBITMQ_SOCKET_TIMEOUT_SECONDS = 2.5

    parameters = connection_parameters(host="broker", port=5672, user="u", password="p")

    assert (parameters.connection_attempts, parameters.socket_timeout) == (7, 2.5)


@pytest.mark.unit
def test_lost_connection_exits_non_zero_without_acknowledging(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    channel = _LostConnectionChannel()

    class _Consumer(NotificationEventConsumer):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(connection=_ClosedConnection(), channel=channel, **kwargs)

    monkeypatch.setattr("notifications.management.commands.consume_events.NotificationEventConsumer", _Consumer)

    with pytest.raises(CommandError, match="RabbitMQ connection lost"):
        call_command("consume_events")
    assert "notification_consumer_connection_lost" in capsys.readouterr().out
    assert (channel.acks, channel.nacks) == ([], [])

    with pytest.raises(SystemExit) as exit_info:  # how the process ends when run as manage.py consume_events
        Command().run_from_argv(["manage.py", "consume_events"])
    assert exit_info.value.code == 1


@pytest.mark.unit
def test_unreachable_broker_at_start_exits_non_zero_after_bounded_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def refuse(parameters: Any) -> Any:
        seen.append(parameters)
        raise pika.exceptions.AMQPConnectionError("connection refused (injected)")

    monkeypatch.setattr(consumer_module.pika, "BlockingConnection", refuse)

    with pytest.raises(CommandError):
        call_command("consume_events")
    assert seen[0].connection_attempts == 3


@pytest.mark.unit
def test_unresolvable_broker_host_exits_non_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """Found by the real-dependency check: pika raises socket.gaierror itself when the host name does not resolve."""

    def unresolvable(_parameters: Any) -> Any:
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(consumer_module.pika, "BlockingConnection", unresolvable)

    with pytest.raises(CommandError, match="RabbitMQ connection lost"):
        call_command("consume_events")
