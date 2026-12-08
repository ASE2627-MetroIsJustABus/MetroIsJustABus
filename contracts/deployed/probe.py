"""NFR-083 preserved consumer assertions against real deployed providers.

Runs in the fixed ticketing consumer test image. No mocked HTTP/AMQP transport.
Only this executable's test dependencies are added to the production image.
"""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any  # Any: validated HTTP and event JSON

from jsonschema import Draft4Validator, Draft202012Validator, FormatChecker, ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT4

HERE = Path(__file__).resolve().parent
PAYMENT = json.loads((HERE / "baselines/payment-sim.v1.json").read_text())
EVENT = json.loads((HERE / "baselines/ticket-purchased.v1.schema.json").read_text())
URI = "urn:metro:preserved-payment-v1"
REGISTRY = Registry().with_resource(URI, Resource.from_contents(PAYMENT, default_specification=DRAFT4))
OP = PAYMENT["paths"]["/api/payment-sim/v1/payments"]["post"]


def validate(schema: dict[str, Any], value: Any, label: str) -> None:
    root = {"$ref": URI + schema["$ref"]} if "$ref" in schema else schema
    try:
        Draft4Validator(root, registry=REGISTRY, format_checker=FormatChecker()).validate(value)
    except ValidationError as exc:
        raise AssertionError(f"{label}: {exc.message}") from exc


def validate_payment_response(status: int, body: dict[str, Any]) -> None:
    assert str(status) in OP["responses"], f"PAYMENT_STATUS_CONTRACT: undeclared status {status}"
    validate(OP["responses"][str(status)]["content"]["application/json"]["schema"], body, "PAYMENT_RESPONSE_CONTRACT")


def validate_event(message: dict[str, Any]) -> None:
    try:
        Draft202012Validator(EVENT, format_checker=FormatChecker()).validate(message)
    except ValidationError as exc:
        raise AssertionError(f"EVENT_CONTRACT: {exc.message}") from exc


def check_http() -> dict[str, Any]:
    from django.conf import settings

    from common.http import ServiceHttpClient
    from purchases.clients import HttpPaymentClient

    transport = ServiceHttpClient(settings.PAYMENT_SIM_URL, settings.PAYMENT_SIM_TOKEN)
    observations: list[dict[str, Any]] = []

    def request_hook(request: Any) -> None:  # Any: actual httpx request
        assert request.url.path == "/api/payment-sim/v1/payments", "PAYMENT_REQUEST_PATH"
        assert request.headers["Authorization"] == f"Bearer {settings.PAYMENT_SIM_TOKEN}", "PAYMENT_SERVICE_AUTH"
        uuid.UUID(request.headers["Idempotency-Key"])
        validate(
            OP["requestBody"]["content"]["application/json"]["schema"],
            json.loads(request.content),
            "PAYMENT_REQUEST_CONTRACT",
        )

    def response_hook(response: Any) -> None:  # Any: actual httpx response over TCP
        response.read()
        validate_payment_response(response.status_code, response.json())
        observations.append(
            {"path": response.request.url.path, "status": response.status_code, "body": response.json()}
        )

    # Hooks observe real traffic; they do not supply or replace responses.
    transport._client.event_hooks = {"request": [request_hook], "response": [response_hook]}
    client = HttpPaymentClient(transport)
    for token, expected, status in (
        ("sim_approve", "APPROVED", 200),
        ("sim_decline", "DECLINED", 200),
        ("sim_error", "UNCERTAIN", 500),
    ):
        result = client.pay(idempotency_key=uuid.uuid4(), amount_cents=150, currency="EUR", payment_method_token=token)
        assert result.outcome.value == expected, f"PAYMENT_CONSUMER_EXPECTATION: {token} returned {result.outcome}"
        assert observations[-1]["status"] == status, f"PAYMENT_STATUS_EXPECTATION: {token} expected {status}"
        if expected == "APPROVED":
            assert result.payment_id, "PAYMENT_CONSUMER_EXPECTATION: approval needs paymentId"
        if expected == "DECLINED":
            assert result.reason == "DECLINED", "PAYMENT_CONSUMER_EXPECTATION: decline reason changed"
    key = uuid.uuid4()
    client.pay(idempotency_key=key, amount_cents=150, currency="EUR", payment_method_token="sim_approve")
    conflict = client.pay(idempotency_key=key, amount_cents=151, currency="EUR", payment_method_token="sim_approve")
    assert conflict.outcome.value == "UNCERTAIN", "PAYMENT_CONSUMER_EXPECTATION: 409 must remain uncertain"
    assert observations[-1]["status"] == 409, "PAYMENT_STATUS_EXPECTATION: changed idempotent request needs 409"
    # Deliberately malformed request bypasses only the local request assertion,
    # not network, provider authentication, serializer or response validation.
    transport._client.event_hooks["request"] = []
    invalid = transport.post_json(
        "/api/payment-sim/v1/payments", json={"amountCents": 150}, headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    assert invalid.status_code == 400, "PAYMENT_INVALID_REQUEST: expected 400"
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR", "PAYMENT_INVALID_REQUEST: error semantics changed"
    transport._client.close()
    return {"result": "passed", "case": "http", "observations": observations}


def check_event() -> dict[str, Any]:
    import httpx
    import pika
    from django.conf import settings

    from outbox.models import OutboxEvent
    from ticket_types.models import TicketType

    password = Path(os.environ["DEMO_PASSWORD_FILE"]).read_text().strip()  # freshly generated by this task
    email = os.environ["DEMO_EMAIL"]
    http = httpx.Client(headers={"Host": "localhost"}, timeout=5)
    login = http.post("http://core-api:8000/api/core/v1/auth/login", json={"email": email, "password": password})
    if login.status_code == 401:
        registered = http.post(
            "http://core-api:8000/api/core/v1/auth/register",
            json={"email": email, "password": password, "fullName": "Contract passenger"},
        )
        assert registered.status_code == 201, "CONTRACT_SETUP_AUTH: registration failed"
        login = http.post("http://core-api:8000/api/core/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, "CONTRACT_SETUP_AUTH: login failed"
    session = login.json()
    http.headers["Authorization"] = f"Bearer {session['accessToken']}"
    correlation = str(uuid.uuid4())
    http.headers["X-Correlation-Id"] = correlation
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.RABBITMQ_HOST,
            port=settings.RABBITMQ_PORT,
            credentials=pika.PlainCredentials(settings.RABBITMQ_USER, settings.RABBITMQ_PASSWORD),
        )
    )
    channel = connection.channel()
    queue = channel.queue_declare(queue="", exclusive=True, auto_delete=True).method.queue
    channel.queue_bind(queue=queue, exchange="metro.events", routing_key="ticketing.ticket.purchased")
    purchase_id = None
    try:
        ticket_type = TicketType.objects.get(code="DEMO")
        receipt = http.post(
            "http://ticketing-api:8000/api/ticketing/v1/purchases",  # gitleaks:allow
            headers={"Idempotency-Key": str(uuid.uuid4())},
            json={"ticketTypeId": str(ticket_type.id), "expectedPriceCents": 150, "paymentMethodToken": "sim_approve"},
        )
        assert receipt.status_code == 201, f"EVENT_SETUP_PURCHASE: expected 201, got {receipt.status_code}"
        purchase = receipt.json()
        purchase_id = purchase["id"]
        deadline = time.monotonic() + 15
        wire = None
        while time.monotonic() < deadline:
            method, properties, body = channel.basic_get(queue=queue, auto_ack=True)
            if method is not None:
                candidate = json.loads(body)
                if candidate.get("payload", {}).get("purchaseId") == purchase_id:
                    wire = candidate
                    assert properties.message_id == wire["eventId"], "EVENT_MESSAGE_ID"
                    assert properties.delivery_mode == 2, "EVENT_PERSISTENCE"
                    break
            connection.process_data_events(time_limit=0.1)
        assert wire is not None, "EVENT_TRANSPORT: real relay message did not arrive"
        # The exact real wire message is available even when the schema assertion fails.
        print("WIRE_EVENT=" + json.dumps({"event_id": wire["eventId"], "purchase_id": purchase_id}))
        validate_event(wire)
        assert wire["payload"]["passengerId"] == session["user"]["id"], "EVENT_PASSENGER"
        assert wire["correlationId"] == correlation, "EVENT_CORRELATION"
        row = OutboxEvent.objects.get(event_id=wire["eventId"])
        assert row.body == wire, "EVENT_WIRE_DIFFERS_FROM_OUTBOX"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            inbox = http.get("http://notification-api:8000/api/notifications/v1/inbox")  # gitleaks:allow
            assert inbox.status_code == 200, "EVENT_RECEIVER_HTTP"
            records = [item for item in inbox.json()["items"] if item["eventId"] == wire["eventId"]]
            if records:
                assert len(records) == 1 and purchase["ticketId"] in records[0]["body"], "EVENT_CONSUMER_EXPECTATION"
                return {"result": "passed", "case": "event", "wire": wire, "notification": records[0]}
            time.sleep(0.1)
        raise AssertionError("EVENT_CONSUMER_EXPECTATION: persisted confirmation did not arrive")
    finally:
        connection.close()
        http.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=("http", "event", "auth"), required=True)
    args = parser.parse_args()
    try:
        sys.path.insert(0, os.getcwd())
        os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
        import django

        django.setup()
        if args.case == "auth":
            from service_auth_probe import check_service_auth

            result = check_service_auth()
        else:
            result = check_http() if args.case == "http" else check_event()
    except AssertionError as exc:
        print("CONTRACT_RESULT=" + json.dumps({"result": "failed", "case": args.case, "assertion": str(exc)}))
        sys.exit(2)
    except Exception as exc:
        print(
            "CONTRACT_RESULT="
            + json.dumps({"result": "infrastructure_error", "case": args.case, "error_type": type(exc).__name__})
        )
        sys.exit(3)
    print("CONTRACT_RESULT=" + json.dumps(result))
