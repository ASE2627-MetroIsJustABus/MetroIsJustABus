"""NFR-012: the outbox relay's RabbitMQ connection is bounded and a broker failure never loses or duplicates events.

Design: .ai/sdd/specs/call-timeouts/design.md, calls #2/#3.
"""

import socket
import uuid
from typing import Any

import pika
import pika.exceptions
import pytest
from django.conf import LazySettings
from django.core.management import call_command
from django.core.management.base import CommandError

from outbox.management.commands.publish_outbox import Command
from outbox.models import OutboxEvent
from outbox.publisher import BrokerUnavailable, OutboxPublisher, connection_parameters


@pytest.fixture(autouse=True)
def _broker_credentials(settings: Any) -> None:
    """NFR-053 requires explicit non-guest broker credentials; these tests are about an unavailable broker."""
    settings.RABBITMQ_USER = "nfr012-test"
    settings.RABBITMQ_PASSWORD = "nfr012-test-password"  # gitleaks:allow


pytestmark = [pytest.mark.req("NFR-012")]


def _pending_row() -> OutboxEvent:
    event_id = uuid.uuid4()
    return OutboxEvent.objects.create(
        event_id=event_id,
        event_type="TestEvent",
        routing_key="test.event.happened",
        body={"eventId": str(event_id), "correlationId": "corr-nfr012"},
    )


class _RefusingBroker:
    """Stands in for pika.BlockingConnection: records the parameters, then fails like an unreachable broker."""

    def __init__(self) -> None:
        self.parameters: list[Any] = []

    def __call__(self, parameters: Any) -> Any:
        self.parameters.append(parameters)
        raise pika.exceptions.AMQPConnectionError("connection refused (injected)")


class _NackingChannel:
    is_closed = False

    def exchange_declare(self, **_: Any) -> None: ...

    def confirm_delivery(self) -> None: ...

    def add_on_return_callback(self, _callback: Any) -> None: ...

    def basic_publish(self, **_: Any) -> bool:
        return False  # broker did not confirm

    def close(self) -> None: ...


@pytest.mark.unit
def test_connection_parameters_come_from_settings_with_the_agreed_defaults() -> None:
    parameters = connection_parameters(host="broker", port=5672, user="u", password="p")

    assert (parameters.host, parameters.port) == ("broker", 5672)
    assert parameters.socket_timeout == 5.0
    assert parameters.stack_timeout == 10.0
    assert parameters.connection_attempts == 3
    assert parameters.retry_delay == 2.0
    assert parameters.heartbeat == 60
    assert parameters.blocked_connection_timeout == 300.0


@pytest.mark.unit
def test_changed_settings_reach_pika(settings: LazySettings) -> None:
    settings.RABBITMQ_SOCKET_TIMEOUT_SECONDS = 1.5
    settings.RABBITMQ_STACK_TIMEOUT_SECONDS = 4.0
    settings.RABBITMQ_CONNECTION_ATTEMPTS = 5
    settings.RABBITMQ_RETRY_DELAY_SECONDS = 0.5

    parameters = connection_parameters(host="broker", port=5672, user="u", password="p")

    assert (parameters.socket_timeout, parameters.stack_timeout) == (1.5, 4.0)
    assert (parameters.connection_attempts, parameters.retry_delay) == (5, 0.5)


@pytest.mark.django_db
def test_unreachable_broker_leaves_rows_pending_and_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    row = _pending_row()
    broker = _RefusingBroker()
    monkeypatch.setattr(pika, "BlockingConnection", broker)

    with pytest.raises(BrokerUnavailable):
        OutboxPublisher(host="broker", user="u", password="p").publish_pending()

    assert broker.parameters[0].connection_attempts == 3  # the bounded parameters were used
    row.refresh_from_db()
    assert (row.status, row.attempts, row.published_at) == (OutboxEvent.Status.PENDING, 0, None)
    assert OutboxEvent.objects.count() == 1


@pytest.mark.django_db
def test_unconfirmed_publish_leaves_the_row_pending() -> None:
    row = _pending_row()

    result = OutboxPublisher(channel=_NackingChannel()).publish_pending()

    assert (result.published, result.failed) == (0, 1)
    row.refresh_from_db()
    assert (row.status, row.attempts) == (OutboxEvent.Status.PENDING, 1)


@pytest.mark.django_db
def test_relay_command_exits_non_zero_with_one_log_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    row = _pending_row()
    monkeypatch.setattr(pika, "BlockingConnection", _RefusingBroker())

    with pytest.raises(CommandError, match="RabbitMQ is unavailable"):
        call_command("publish_outbox", "--once")
    assert capsys.readouterr().out.count("outbox_relay_connection_failed") == 1

    # run_from_argv closes all DB connections when it ends; keep the test's transaction open (PostgreSQL in CI).
    monkeypatch.setattr("django.core.management.base.connections.close_all", lambda: None)
    with pytest.raises(SystemExit) as exit_info:  # how the process ends when run as manage.py publish_outbox
        Command().run_from_argv(["manage.py", "publish_outbox"])
    assert exit_info.value.code == 1
    row.refresh_from_db()
    assert row.status == OutboxEvent.Status.PENDING


@pytest.mark.django_db
def test_unresolvable_broker_host_is_treated_like_an_unavailable_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Found by the real-dependency check: pika raises socket.gaierror itself when the host name does not resolve."""
    row = _pending_row()

    def unresolvable(_parameters: Any) -> Any:
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(pika, "BlockingConnection", unresolvable)

    with pytest.raises(CommandError, match="RabbitMQ is unavailable"):
        call_command("publish_outbox", "--once")
    row.refresh_from_db()
    assert (row.status, row.attempts) == (OutboxEvent.Status.PENDING, 0)


class _ConnectionDroppingChannel(_NackingChannel):
    def __init__(self) -> None:
        self.publishes = 0

    def basic_publish(self, **_: Any) -> bool:
        self.publishes += 1
        raise pika.exceptions.StreamLostError("Transport indicated EOF (injected)")


@pytest.mark.django_db
def test_connection_lost_while_publishing_stops_the_pass_and_leaves_rows_pending() -> None:
    """CT-05: a lost connection is not a per-message failure; the relay stops instead of failing every row."""
    first, second = _pending_row(), _pending_row()
    channel = _ConnectionDroppingChannel()

    with pytest.raises(BrokerUnavailable, match="StreamLostError"):
        OutboxPublisher(channel=channel).publish_pending()

    assert channel.publishes == 1
    for row in (first, second):
        row.refresh_from_db()
        assert (row.status, row.attempts) == (OutboxEvent.Status.PENDING, 0)
