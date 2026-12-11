"""NFR-025 / NFR-085 / NFR-015 / NFR-021: RabbitMQ restarts under the ticketing outbox relay (FR-RESTART-1).

Setup: a durable queue bound to ticketing.ticket.purchased; purchase A is published and left unconsumed. The relay
keeps its connection, the RabbitMQ application restarts (`rabbitmqctl stop_app` / `start_app` in the throw-away
broker container: every connection drops, durable queues are recovered from disk), purchase B is completed.

Expected invariants: one ticket per purchase; each TicketPurchased event reaches the queue exactly once, A included
(persistent message on a durable queue survives the restart); no event is lost while the broker is down.
Recovery checks: the relay with the stale connection fails with BrokerUnavailable and leaves B PENDING with its attempt
rolled back; a restarted relay publishes B once; a further pass publishes nothing.

Needs PostgreSQL, RabbitMQ and FAILURE_RECOVERY_RABBITMQ_CONTAINER (the broker's container name), all provided by
scripts/test/run-failure-recovery.sh --all, scripts/ci/run-dev-integration.sh and scripts/ci-check.sh. Without a
reachable broker it skips with the reason (CI test-ticketing has none); those runners fail on any skip. A reachable
broker without the container name skips too (the
ticketing suite also runs inside the deployed-contracts stacks, whose broker this test must not restart); a container
name without docker fails.
"""

import json
import os
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from typing import Any  # Any: pika connection, channel and frames
from unittest.mock import Mock

import pika
import pytest
from django.conf import settings
from metro_common.events import TicketPurchasedV1

from outbox.models import OutboxEvent
from outbox.publisher import DEFAULT_EXCHANGE, BrokerUnavailable, OutboxPublisher
from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from purchases.services import PurchaseRequest, create_purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [
    pytest.mark.integration,
    pytest.mark.django_db(transaction=True),
    pytest.mark.req("NFR-025", "NFR-085", "NFR-015", "NFR-021"),
]
RESTART_TIMEOUT_SECONDS = 90


def _params() -> Any:
    return pika.ConnectionParameters(
        host=settings.RABBITMQ_HOST,
        port=settings.RABBITMQ_PORT,
        credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
    )


def _broker_container() -> str:
    try:
        with socket.create_connection((settings.RABBITMQ_HOST, settings.RABBITMQ_PORT), timeout=2):
            pass
    except OSError as exc:  # CI test-ticketing has no broker; the runner and the integration gates fail on a skip
        pytest.skip(f"RabbitMQ not reachable at {settings.RABBITMQ_HOST}:{settings.RABBITMQ_PORT}: {exc}")
    container = os.environ.get("FAILURE_RECOVERY_RABBITMQ_CONTAINER", "")
    if not container:
        # A broker this test may not restart (e.g. the ticketing suite run inside the deployed-contracts stacks).
        # The environments that own a throw-away broker set the variable and fail on any skip.
        pytest.skip("FAILURE_RECOVERY_RABBITMQ_CONTAINER not set: no restartable broker container")
    if shutil.which("docker") is None:
        pytest.fail("FAILURE_RECOVERY_RABBITMQ_CONTAINER is set but docker is not on PATH")
    return container


def _restart_broker(container: str) -> None:
    """Restart the RabbitMQ application in its container and wait until an AMQP login succeeds again.

    `rabbitmqctl stop_app` closes every client connection and stops the broker; `start_app` recovers durable queues and
    persistent messages from disk. The container keeps running, so its published host port stays the same (a
    `docker restart` would get a new random host port from Docker and strand the rest of the test session).
    """
    for action in ("stop_app", "start_app"):
        subprocess.run(  # noqa: S603, S607
            ["docker", "exec", "--user", "rabbitmq", container, "rabbitmqctl", "-q", action],
            check=True,
            capture_output=True,
        )
    deadline = time.monotonic() + RESTART_TIMEOUT_SECONDS
    while True:  # ready = an AMQP login succeeds again, not just an open port
        try:
            pika.BlockingConnection(_params()).close()
            return
        except pika.exceptions.AMQPError:
            if time.monotonic() >= deadline:
                pytest.fail(f"RabbitMQ did not come back within {RESTART_TIMEOUT_SECONDS}s")
            time.sleep(1)


@pytest.fixture
def durable_queue() -> Iterator[tuple[str, str]]:
    container = _broker_container()
    name = f"nfr025-restart-{uuid.uuid4()}"
    connection = pika.BlockingConnection(_params())
    channel = connection.channel()
    channel.exchange_declare(exchange=DEFAULT_EXCHANGE, exchange_type="topic", durable=True)
    channel.queue_declare(queue=name, durable=True)
    channel.queue_bind(queue=name, exchange=DEFAULT_EXCHANGE, routing_key=TicketPurchasedV1.ROUTING_KEY)
    connection.close()
    yield container, name
    connection = pika.BlockingConnection(_params())
    connection.channel().queue_delete(queue=name)
    connection.close()


def _purchase(ticket_type: TicketType) -> OutboxEvent:
    payment = Mock(spec=PaymentClient)
    payment.pay.return_value = PaymentResult(PaymentOutcome.APPROVED, payment_id=str(uuid.uuid4()))
    outcome = create_purchase(
        PurchaseRequest(
            passenger_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=ticket_type.id,
            expected_price_cents=150,
            payment_method_token="sim_approve",
        ),
        payment_client=payment,
        correlation_id="nfr025-broker-restart",
    )
    assert outcome.http_status == 201
    return OutboxEvent.objects.get(body__payload__purchaseId=str(outcome.purchase_id))


def _drain(queue: str) -> list[str]:
    """Every message on the queue, by eventId (consumed): stops after one second with no new message, at most 10 s."""
    connection = pika.BlockingConnection(_params())
    channel = connection.channel()
    seen: list[str] = []
    quiet_since = time.monotonic()
    hard_stop = quiet_since + 10
    while time.monotonic() - quiet_since < 1 and time.monotonic() < hard_stop:
        method, _, body = channel.basic_get(queue=queue, auto_ack=True)
        if method is None:
            time.sleep(0.1)
            continue
        seen.append(json.loads(body)["eventId"])
        quiet_since = time.monotonic()
    connection.close()
    return seen


def test_fr_restart_1_relay_survives_a_broker_restart_without_loss_or_duplicates(
    durable_queue: tuple[str, str],
) -> None:
    container, queue = durable_queue
    ticket_type = TicketType.objects.create(
        code="SINGLE", name="Single", description="One journey.", price_cents=150, currency="EUR", terms={"journeys": 1}
    )
    relay = OutboxPublisher()
    a = _purchase(ticket_type)
    assert relay.publish_pending().published == 1  # A on the queue, unconsumed

    _restart_broker(container)
    b = _purchase(ticket_type)  # completed while the relay's connection is stale

    with pytest.raises(BrokerUnavailable):
        relay.publish_pending()  # the old relay process stops; its restart policy starts a new one
    b.refresh_from_db()
    assert (b.status, b.attempts) == (OutboxEvent.Status.PENDING, 0), "B lost or its failed attempt kept"
    relay.close()

    restarted = OutboxPublisher()
    try:
        result = restarted.publish_pending()
        assert (result.published, result.failed) == (1, 0)
        assert restarted.publish_pending().published == 0  # nothing is published twice
    finally:
        restarted.close()

    a.refresh_from_db()
    b.refresh_from_db()
    assert (a.status, a.attempts) == (OutboxEvent.Status.PUBLISHED, 1)
    assert (b.status, b.attempts) == (OutboxEvent.Status.PUBLISHED, 1)
    assert sorted(_drain(queue)) == sorted([str(a.event_id), str(b.event_id)])  # A survived, B arrived, once each
    assert Ticket.objects.count() == 2
