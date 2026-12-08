"""NFR-012: ticketing -> payment-sim has bounded timeouts and a defined result when payment-sim fails.

Design: .ai/sdd/specs/call-timeouts/design.md, call #1. The caller result (202 PENDING + Retry-After) is pending OQ-01.
"""

import socket
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from django.conf import LazySettings
from rest_framework.test import APIClient

from common.http import ServiceHttpClient
from outbox.models import OutboxEvent
from purchases.clients import HttpPaymentClient, PaymentOutcome
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

PURCHASES = "/api/ticketing/v1/purchases"

pytestmark = [pytest.mark.req("NFR-012")]


def _raise(exc_type: type[httpx.HTTPError]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_type("injected", request=request)

    return handler


def _status(code: int) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(code, json={"error": {"code": "INTERNAL"}})

    return handler


FAULTS = {
    "connect-timeout": _raise(httpx.ConnectTimeout),
    "read-timeout": _raise(httpx.ReadTimeout),
    "connection-refused": _raise(httpx.ConnectError),
    "http-500": _status(500),
    "http-503": _status(503),
}


class CountingTransport(httpx.MockTransport):
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.calls = 0

        def counted(request: httpx.Request) -> httpx.Response:
            self.calls += 1
            return handler(request)

        super().__init__(counted)


def _use_payment_transport(monkeypatch: pytest.MonkeyPatch, transport: httpx.BaseTransport) -> None:
    client = HttpPaymentClient(ServiceHttpClient("http://payment-sim.test", "fake-token", transport=transport))
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: client)


def _buy(client: APIClient, ticket_type: TicketType, key: str) -> Any:
    return client.post(
        PURCHASES,
        {"ticketTypeId": str(ticket_type.id), "expectedPriceCents": 150, "paymentMethodToken": "sim_approve"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize("fault", list(FAULTS))
def test_payment_failure_returns_202_pending_without_ticket_or_event(
    passenger: APIClient,
    ticket_type: TicketType,
    monkeypatch: pytest.MonkeyPatch,
    settings: LazySettings,
    fault: str,
) -> None:
    transport = CountingTransport(FAULTS[fault])
    _use_payment_transport(monkeypatch, transport)

    response = _buy(passenger, ticket_type, str(uuid.uuid4()))

    assert response.status_code == 202
    assert response.json()["status"] == "PENDING"
    assert response["Retry-After"] == str(settings.PURCHASE_RETRY_AFTER_SECONDS)
    assert "Traceback" not in response.content.decode()
    purchase = Purchase.objects.get()
    assert (purchase.status, purchase.attempts) == (Purchase.Status.PENDING, 1)
    assert transport.calls == 1  # exactly one payment attempt in the request (ticket-purchase N-09)
    assert not Ticket.objects.exists()
    assert not OutboxEvent.objects.exists()


@pytest.mark.integration
@pytest.mark.django_db
def test_client_retry_with_the_same_key_replays_pending_without_calling_payment_sim_again(
    passenger: APIClient, ticket_type: TicketType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Documents that recovery is not driven by client retries; it belongs to the reconciler (MET-27)."""
    transport = CountingTransport(FAULTS["read-timeout"])
    _use_payment_transport(monkeypatch, transport)
    key = str(uuid.uuid4())

    first = _buy(passenger, ticket_type, key)
    second = _buy(passenger, ticket_type, key)

    assert (first.status_code, second.status_code) == (202, 202)
    assert second.json()["id"] == first.json()["id"]
    assert transport.calls == 1
    assert Purchase.objects.get().attempts == 1
    assert not Ticket.objects.exists()


@pytest.mark.unit
def test_http_client_uses_the_configured_timeouts(settings: LazySettings) -> None:
    assert (settings.HTTP_CONNECT_TIMEOUT_SECONDS, settings.HTTP_READ_TIMEOUT_SECONDS) == (1.0, 3.0)
    default = ServiceHttpClient("http://payment-sim.test", "t")._client.timeout
    assert (default.connect, default.read, default.write, default.pool) == (1.0, 3.0, 3.0, 3.0)

    settings.HTTP_CONNECT_TIMEOUT_SECONDS = 0.5
    settings.HTTP_READ_TIMEOUT_SECONDS = 2.0
    changed = ServiceHttpClient("http://payment-sim.test", "t")._client.timeout
    assert (changed.connect, changed.read) == (0.5, 2.0)


@pytest.fixture
def silent_server() -> Iterator[int]:
    """A TCP server that accepts connections and never answers (a hung dependency)."""
    server = socket.create_server(("127.0.0.1", 0))
    accepted: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        server.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = server.accept()
                accepted.append(conn)
            except TimeoutError:
                continue

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield server.getsockname()[1]
    finally:
        stop.set()
        thread.join(timeout=2)
        for conn in accepted:
            conn.close()
        server.close()


# No `unit` marker: these two open real loopback sockets.
def test_a_hung_payment_sim_is_abandoned_after_the_read_timeout(silent_server: int, settings: LazySettings) -> None:
    settings.HTTP_READ_TIMEOUT_SECONDS = 0.3
    client = HttpPaymentClient(ServiceHttpClient(f"http://127.0.0.1:{silent_server}", "t"))

    started = time.monotonic()
    result = client.pay(idempotency_key=uuid.uuid4(), amount_cents=150, currency="EUR", payment_method_token="x")
    elapsed = time.monotonic() - started

    assert result.outcome is PaymentOutcome.UNCERTAIN
    assert 0.3 <= elapsed < 2.0


def test_a_refused_connection_is_uncertain_immediately() -> None:
    with socket.create_server(("127.0.0.1", 0)) as probe:
        closed_port = probe.getsockname()[1]  # closed again when the block ends
    client = HttpPaymentClient(ServiceHttpClient(f"http://127.0.0.1:{closed_port}", "t"))

    started = time.monotonic()
    result = client.pay(idempotency_key=uuid.uuid4(), amount_cents=150, currency="EUR", payment_method_token="x")

    assert result.outcome is PaymentOutcome.UNCERTAIN
    assert time.monotonic() - started < 2.0
