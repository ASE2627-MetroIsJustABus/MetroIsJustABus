"""Test-only real HTTP barriers, run only in a migrated disposable DATA-01 store."""

import json
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any  # Any: HTTP/semantic evidence JSON
from unittest.mock import patch
from wsgiref.simple_server import WSGIRequestHandler, make_server

import httpx
from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.db import connections
from metro_common.testdata import AT, id_for

from common.http import ServiceHttpClient
from outbox.models import OutboxEvent
from outbox.publisher import OutboxPublisher
from purchases.clients import HttpPaymentClient, get_payment_client
from purchases.models import Purchase
from purchases.services import reconcile_due_purchases
from tickets.models import Ticket, TicketStateChange, ValidationAttempt

PURCHASES = "/api/ticketing/v1/purchases"
VALIDATIONS = "/api/ticketing/v1/validations"


class QuietWSGI(WSGIRequestHandler):
    def log_message(self, _format: str, *args: object) -> None:
        pass  # Test server avoids recording request credentials/payloads.


@contextmanager
def application() -> Iterator[str]:
    server = make_server("127.0.0.1", 0, get_wsgi_application(), handler_class=QuietWSGI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


@contextmanager
def drop_after_response(upstream: str, barrier: Callable[[httpx.Response], None]) -> Iterator[tuple[str, list[int]]]:
    statuses: list[int] = []
    errors: list[BaseException] = []

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            try:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                headers = {k: v for k, v in self.headers.items() if k.lower() not in {"host", "connection"}}
                with httpx.Client(timeout=10, trust_env=False) as client:
                    response = client.post(upstream + self.path, content=body, headers=headers)
                barrier(response)  # Separate thread/DB connection observes committed effects.
                statuses.append(response.status_code)
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", statuses
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()
        if errors:
            raise errors[0]


def lose_response(
    client: httpx.Client, proxy: str, path: str, payload: dict[str, Any], headers: dict[str, str]
) -> None:
    try:
        client.post(proxy + path, json=payload, headers=headers)
    except httpx.RemoteProtocolError:
        return
    raise AssertionError("Caller received the deliberately dropped response")


def purchase_state(key: str) -> dict[str, Any]:
    p = Purchase.objects.get(passenger_id=id_for("user:passenger"), idempotency_key=key)
    return {
        "purchase_id": str(p.id),
        "status": p.status,
        "tickets": list(Ticket.objects.filter(purchase=p).values_list("id", flat=True)),
        "events": list(
            OutboxEvent.objects.filter(body__payload__purchaseId=str(p.id)).values_list("event_id", flat=True)
        ),
    }


def run(token: str) -> dict[str, Any]:
    assert settings.DATA01_TARGET.startswith("data01-") and connections["default"].vendor == "postgresql"
    result: dict[str, Any] = {}
    payload = {"ticketTypeId": str(id_for("type:ten")), "expectedPriceCents": 1200, "paymentMethodToken": "sim_approve"}
    headers = {"Authorization": "Bearer " + token, "Idempotency-Key": str(id_for("met98:purchase"))}
    with (
        patch("common.clock.SystemClock.now", return_value=AT),
        application() as app,
        httpx.Client(timeout=15, trust_env=False) as client,
    ):
        assert client.post(app + PURCHASES, json=payload).status_code == 401
        before: dict[str, Any] = {}
        first_receipt: dict[str, Any] = {}

        def committed(response: httpx.Response) -> None:
            assert response.status_code == 201
            before.update(purchase_state(headers["Idempotency-Key"]))
            first_receipt.update(response.json())
            assert before["status"] == "COMPLETED" and len(before["tickets"]) == len(before["events"]) == 1
            assert first_receipt["ticketId"] == str(before["tickets"][0])

        with drop_after_response(app, committed) as (proxy, statuses):
            lose_response(client, proxy, PURCHASES, payload, headers)
            assert statuses == [201]
        replay = client.post(app + PURCHASES, json=payload, headers=headers)
        assert replay.status_code == 201 and replay.json() == first_receipt
        assert purchase_state(headers["Idempotency-Key"]) == before
        conflict = client.post(app + PURCHASES, json={**payload, "expectedPriceCents": 1201}, headers=headers)
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        control = client.post(
            app + PURCHASES, json=payload, headers={**headers, "Idempotency-Key": str(id_for("met98:control"))}
        )
        assert control.status_code == 201 and control.json()["id"] != before["purchase_id"]
        result["purchase"] = {
            "lost_upstream_status": 201,
            "caller": "RemoteProtocolError",
            "replay_status": 201,
            "replayed_body_equal": True,
            "later_device_time_status": 200,
            "conflict_status": 409,
            "new_purchase_status": 201,
            "control_purchase_id": control.json()["id"],
            **before,
        }

        ticket_id = str(before["tickets"][0])
        validation = {"ticketId": ticket_id, "validatorId": str(id_for("validator:CEN")), "usedAt": AT.isoformat()}
        vh = {"Authorization": "Bearer " + settings.VALIDATOR_TOKEN, "Idempotency-Key": str(id_for("met98:validation"))}
        assert client.post(app + VALIDATIONS, json=validation).status_code == 401

        def validation_state() -> dict[str, Any]:
            t = Ticket.objects.get(pk=ticket_id)
            return {
                "attempts": list(ValidationAttempt.objects.filter(ticket=t).values_list("id", flat=True)),
                "remaining": t.remaining_journeys,
                "version": t.version,
                "changes": TicketStateChange.objects.filter(ticket=t).count(),
                "outbox": OutboxEvent.objects.count(),
            }

        first_validation: dict[str, Any] = {}
        state: dict[str, Any] = {}

        def validation_committed(response: httpx.Response) -> None:
            assert response.status_code == 200 and response.json()["result"] == "ACCEPTED"
            first_validation.update(response.json())
            state.update(validation_state())
            assert len(state["attempts"]) == 1 and state["remaining"] == 9
            assert str(state["attempts"][0]) == first_validation["attemptId"]

        with drop_after_response(app, validation_committed) as (proxy, statuses):
            lose_response(client, proxy, VALIDATIONS, validation, vh)
            assert statuses == [200]
        vr = client.post(app + VALIDATIONS, json=validation, headers=vh)
        assert vr.status_code == 200 and vr.json() == first_validation and validation_state() == state
        # TV-AC-10b (MET-195): a lost-response retry whose device clock moved on returns the first result.
        vt = client.post(
            app + VALIDATIONS, json={**validation, "usedAt": (AT + timedelta(seconds=1)).isoformat()}, headers=vh
        )
        assert vt.status_code == 200 and vt.json() == first_validation and validation_state() == state
        # Reusing the key for another ticket is a conflict and changes nothing.
        vc = client.post(app + VALIDATIONS, json={**validation, "ticketId": control.json()["ticketId"]}, headers=vh)
        assert vc.status_code == 409 and validation_state() == state
        control_validation = client.post(
            app + VALIDATIONS,
            json={**validation, "ticketId": control.json()["ticketId"]},
            headers={**vh, "Idempotency-Key": str(id_for("met98:validation-control"))},
        )
        assert (
            control_validation.status_code == 200
            and control_validation.json()["attemptId"] != first_validation["attemptId"]
        )
        result["validation"] = {
            "caller": "RemoteProtocolError",
            "upstream_status": 200,
            "replayed_body_equal": True,
            "conflict_status": 409,
            **state,
        }

        pending_headers = {**headers, "Idempotency-Key": str(id_for("met98:payment-loss"))}
        payment_barrier: dict[str, Any] = {}

        def paid(response: httpx.Response) -> None:
            assert response.status_code == 200 and response.json()["status"] == "APPROVED"
            payment_barrier.update(response.json())

        with drop_after_response(settings.PAYMENT_SIM_URL, paid) as (proxy, statuses):
            payment = HttpPaymentClient(ServiceHttpClient(proxy, settings.PAYMENT_SIM_TOKEN))
            with patch("purchases.api.views.get_payment_client", return_value=payment):
                pending = client.post(app + PURCHASES, json=payload, headers=pending_headers)
            assert statuses == [200] and pending.status_code == 202
        pid = pending.json()["id"]

        def inspect_payment() -> dict[str, Any]:
            response = client.get(
                settings.PAYMENT_SIM_URL + "/api/payment-sim/v1/payments/" + pid,
                headers={"Authorization": "Bearer " + settings.PAYMENT_SIM_TOKEN},
            )
            assert response.status_code == 200
            return response.json()

        payment_inspection = inspect_payment()
        assert (
            payment_inspection["chargeCount"] == 1 and payment_inspection["paymentId"] == payment_barrier["paymentId"]
        )
        pending_state = purchase_state(pending_headers["Idempotency-Key"])
        assert pending_state["status"] == "PENDING" and not pending_state["tickets"] and not pending_state["events"]
        again = client.post(app + PURCHASES, json=payload, headers=pending_headers)
        assert again.status_code == 202 and again.json()["id"] == pid and inspect_payment() == payment_inspection
        with patch("common.clock.SystemClock.now", return_value=AT + timedelta(minutes=2)):
            reconciled = reconcile_due_purchases(payment_client=get_payment_client(), batch_size=10)
        assert reconciled.claimed == reconciled.completed == 1
        terminal = client.post(app + PURCHASES, json=payload, headers=pending_headers)
        assert terminal.status_code == 201 and terminal.json()["id"] == pid
        final = purchase_state(pending_headers["Idempotency-Key"])
        assert final["status"] == "COMPLETED" and len(final["tickets"]) == len(final["events"]) == 1
        assert client.post(app + PURCHASES, json=payload, headers=pending_headers).json() == terminal.json()
        final_payment = inspect_payment()
        assert final_payment["chargeCount"] == 1 and final_payment["paymentId"] == payment_barrier["paymentId"]
        result["payment_response_loss"] = {
            "upstream_status": 200,
            "pending_status": 202,
            "pending_replay": 202,
            "terminal_replay": 201,
            "payment_id": payment_barrier["paymentId"],
            "request_count_before_reconciliation": payment_inspection["requestCount"],
            "request_count_after_reconciliation": final_payment["requestCount"],
            **final,
        }
    connections.close_all()
    return json.loads(json.dumps(result, default=str))


def publish_with_confirmation_loss() -> dict[str, Any]:
    publisher = OutboxPublisher()
    try:
        publisher.setup_topology()
        first = OutboxEvent.objects.filter(status="PENDING").order_by("created_at", "id").first()
        assert first is not None
        event_id = str(first.event_id)
        original = publisher.channel.basic_publish

        def lose_confirmation(*args: object, **kwargs: object) -> None:
            assert original(*args, **kwargs) is not False
            raise ConnectionError("test-only confirmation lost after real broker acceptance")

        with patch.object(publisher.channel, "basic_publish", side_effect=lose_confirmation):
            failed = publisher.publish_pending(batch_size=1)
        first.refresh_from_db()
        assert failed.failed == 1 and first.status == "PENDING" and str(first.event_id) == event_id
        normal = publisher.publish_pending(batch_size=100)
        first.refresh_from_db()
        assert first.status == "PUBLISHED" and str(first.event_id) == event_id and normal.failed == 0
        return {
            "event_id": event_id,
            "broker_confirmed_before_local_loss": True,
            "status_after_loss": "PENDING",
            "status_after_retry": first.status,
        }
    finally:
        publisher.close()
