"""NFR-081: core-backend's outbox on real PostgreSQL 17 and RabbitMQ 4 (no mocks).

Run with the real settings, e.g. by the CI job `test-core` and scripts/ci-check.sh:
    DJANGO_SETTINGS_MODULE=config.settings POSTGRES_*=... RABBITMQ_*=... uv run --group dev pytest -m integration
A missing broker or database fails these tests with a clear message; they never skip (a skip is not evidence).
"""

import socket
import threading
import time
import uuid
from collections.abc import Iterator
from io import StringIO
from typing import Any  # Any: pika channel, method frame and properties

import pika
import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, connections, transaction

from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE, OutboxPublisher

pytestmark = [pytest.mark.integration, pytest.mark.django_db(transaction=True), pytest.mark.req("NFR-081")]


def _require_real_dependencies() -> None:
    if connection.vendor != "postgresql":
        pytest.fail(
            f"NFR-081 integration tests need PostgreSQL, got {connection.vendor}: run with DJANGO_SETTINGS_MODULE=config.settings"
        )
    try:
        with socket.create_connection((settings.RABBITMQ_HOST, settings.RABBITMQ_PORT), timeout=3):
            pass
    except OSError as exc:
        pytest.fail(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}: {exc}")


@pytest.fixture
def bound_queue() -> Iterator[tuple[Any, str, str]]:
    """An exclusive queue bound to a unique routing key on metro.events, declared before publishing."""
    _require_real_dependencies()
    routing_key = f"core.nfr081.{uuid.uuid4().hex}"
    conn = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=settings.RABBITMQ_PORT,
            virtual_host=settings.RABBITMQ_VHOST,
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
            socket_timeout=5,
        )
    )
    channel = conn.channel()
    channel.exchange_declare(exchange=DEFAULT_EXCHANGE, exchange_type="topic", durable=True)
    queue = channel.queue_declare(queue="", exclusive=True, auto_delete=True).method.queue
    channel.queue_bind(queue=queue, exchange=DEFAULT_EXCHANGE, routing_key=routing_key)
    try:
        yield channel, queue, routing_key
    finally:
        conn.close()


def _event(routing_key: str) -> OutboxEvent:
    event_id = uuid.uuid4()
    return OutboxEvent.objects.create(
        event_id=event_id,
        event_type="Nfr081Probe",
        routing_key=routing_key,
        body={"eventId": str(event_id), "type": "Nfr081Probe", "correlationId": "nfr081", "payload": {"n": 1}},
    )


def _get(channel: Any, queue: str, timeout: float = 5.0) -> tuple[Any, Any, bytes] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        method, properties, body = channel.basic_get(queue=queue, auto_ack=True)
        if method is not None:
            return method, properties, body
        time.sleep(0.1)
    return None


def _relay_once() -> str:
    out = StringIO()
    call_command("publish_outbox", "--once", stdout=out)
    return out.getvalue()


def test_relay_publishes_a_pending_event_to_rabbitmq_with_confirms(bound_queue: tuple[Any, str, str]) -> None:
    channel, queue, routing_key = bound_queue
    event = _event(routing_key)

    assert "published=1, failed=0" in _relay_once()
    event.refresh_from_db()
    assert event.status == OutboxEvent.Status.PUBLISHED and event.published_at is not None and event.attempts == 1

    message = _get(channel, queue)
    assert message is not None, "the confirmed event did not reach the bound queue"
    method, properties, body = message
    assert method.routing_key == routing_key
    assert properties.message_id == str(event.event_id) and properties.delivery_mode == 2
    assert f'"eventId":"{event.event_id}"'.encode() in body

    assert "published=0, failed=0" in _relay_once()
    assert _get(channel, queue, timeout=1.0) is None, "a published row was sent again"


def test_unroutable_event_stays_pending_with_mandatory_routing(bound_queue: tuple[Any, str, str]) -> None:
    event = _event(f"core.nfr081.unbound.{uuid.uuid4().hex}")  # no queue is bound to this key

    assert "published=0, failed=1" in _relay_once()
    event.refresh_from_db()
    assert event.status == OutboxEvent.Status.PENDING and event.attempts == 1 and event.published_at is None


def test_a_row_locked_by_another_transaction_is_skipped_not_waited_for(bound_queue: tuple[Any, str, str]) -> None:
    """select_for_update(skip_locked=True) on real PostgreSQL: a second relay never blocks on a claimed row."""
    channel, queue, routing_key = bound_queue
    event = _event(routing_key)
    locked = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        try:
            with transaction.atomic():
                OutboxEvent.objects.select_for_update().get(id=event.id)
                locked.set()
                release.wait(timeout=30)
        finally:
            connections.close_all()

    holder = threading.Thread(target=hold_lock)
    holder.start()
    try:
        assert locked.wait(timeout=10)
        publisher = OutboxPublisher()
        try:
            started = time.monotonic()
            result = publisher.publish_pending()
            elapsed = time.monotonic() - started
        finally:
            publisher.close()
        assert (result.published, result.failed) == (0, 0)
        assert elapsed < 5, f"the relay waited {elapsed:.1f} s on a locked row instead of skipping it"
    finally:
        release.set()
        holder.join(timeout=10)

    assert "published=1, failed=0" in _relay_once()
    assert _get(channel, queue) is not None


def test_postgresql_enforces_the_outbox_constraints() -> None:
    _require_real_dependencies()
    event = _event("core.nfr081.constraints")
    with pytest.raises(IntegrityError), transaction.atomic():
        OutboxEvent.objects.create(event_id=event.event_id, event_type="Dup", routing_key="x", body={})
    with pytest.raises(IntegrityError), transaction.atomic():
        OutboxEvent.objects.filter(id=event.id).update(status="LOST")


def test_unreachable_broker_fails_fast_with_a_clear_message(settings: Any) -> None:
    _require_real_dependencies()
    event = _event("core.nfr081.unreachable")
    with socket.socket() as probe:  # a port nothing listens on
        probe.bind(("127.0.0.1", 0))
        settings.RABBITMQ_HOST, settings.RABBITMQ_PORT = "127.0.0.1", probe.getsockname()[1]
    started = time.monotonic()
    with pytest.raises(CommandError, match="RabbitMQ is unavailable"):
        _relay_once()
    elapsed = time.monotonic() - started
    budget = settings.RABBITMQ_CONNECTION_ATTEMPTS * (
        settings.RABBITMQ_SOCKET_TIMEOUT_SECONDS + settings.RABBITMQ_RETRY_DELAY_SECONDS
    )
    assert elapsed <= budget + 5, f"took {elapsed:.1f} s, more than the configured connection budget"
    event.refresh_from_db()
    assert event.status == OutboxEvent.Status.PENDING
