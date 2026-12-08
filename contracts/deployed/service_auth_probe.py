"""NFR-053 assertions against real services; generated credentials stay in memory."""

import logging
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any  # Any: observed HTTP results, with no credential values


def check_service_auth() -> dict[str, Any]:
    import httpx
    import pika
    from django.conf import settings

    from common.http import ServiceHttpClient
    from purchases.clients import HttpPaymentClient
    from tickets.models import Ticket, ValidationAttempt, Validator
    from validator_sim.client import AuthenticationError, ValidatorSimClient

    observations: list[dict[str, Any]] = []
    body = {"amountCents": 150, "currency": "EUR", "paymentMethodToken": "sim_approve"}
    payment_path = "/api/payment-sim/v1/payments"
    with httpx.Client(headers={"Host": "localhost"}, timeout=5) as http:
        password = Path(os.environ["DEMO_PASSWORD_FILE"]).read_text().strip()
        human_tokens = []
        for role in ("passenger", "staff"):
            email = f"auth-{role}-{os.environ['DEMO_EMAIL']}"
            if role == "passenger":
                register = http.post(
                    "http://core-api:8000/api/core/v1/auth/register",
                    json={"email": email, "password": password, "fullName": "Auth probe passenger"},
                )
                assert register.status_code == 201, "AUTH_SETUP: registration failed"
            login = http.post(
                "http://core-api:8000/api/core/v1/auth/login", json={"email": email, "password": password}
            )
            assert login.status_code == 200 and login.json()["user"]["role"] == role, (
                "AUTH_SETUP: real human login failed"
            )
            human_tokens.append((role, login.json()["accessToken"]))

        def pay(token: str, phase: str, expected: int) -> None:
            transport = ServiceHttpClient(settings.PAYMENT_SIM_URL, token)
            statuses = []
            transport._client.event_hooks = {"response": [lambda response: statuses.append(response.status_code)]}
            key = uuid.uuid4()
            outcome = HttpPaymentClient(transport).pay(
                idempotency_key=key, amount_cents=150, currency="EUR", payment_method_token="sim_approve"
            )
            assert statuses == [expected], f"PAYMENT_AUTH: {phase} expected {expected}, got {statuses}"
            assert outcome.outcome.value == ("APPROVED" if expected == 200 else "UNCERTAIN"), (
                "PAYMENT_AUTH: consumer mapping changed"
            )
            if expected == 401:
                inspect = http.get(
                    settings.PAYMENT_SIM_URL + payment_path + "/" + str(key),
                    headers={"Authorization": f"Bearer {settings.PAYMENT_SIM_TOKEN}"},
                )
                assert inspect.status_code == 404, "PAYMENT_AUTH: denied call created payment state"
            transport._client.close()
            observations.append(
                {"interface": "payment", "phase": phase, "status": expected, "consumer_outcome": outcome.outcome.value}
            )

        pay(settings.PAYMENT_SIM_TOKEN, "authorised", 200)
        for phase, token in [
            ("invalid", "invalid-disposable-credential"),
            ("wrong-service-group", settings.VALIDATOR_TOKEN),
            *human_tokens,
        ]:
            pay(token, phase, 401)
        key = uuid.uuid4()
        missing = http.post(settings.PAYMENT_SIM_URL + payment_path, json=body, headers={"Idempotency-Key": str(key)})
        assert missing.status_code == 401, "PAYMENT_AUTH: missing credential was not rejected"
        assert (
            http.get(
                settings.PAYMENT_SIM_URL + payment_path + "/" + str(key),
                headers={"Authorization": f"Bearer {settings.PAYMENT_SIM_TOKEN}"},
            ).status_code
            == 404
        )
        observations.append({"interface": "payment", "phase": "missing", "status": 401, "no_effect": True})
        try:
            ServiceHttpClient(settings.PAYMENT_SIM_URL, "")
        except ValueError:
            observations.append(
                {"interface": "payment", "phase": "missing-client-config", "result": "rejected-before-network"}
            )
        else:
            raise AssertionError("PAYMENT_AUTH: empty client configuration accepted")
        pay(settings.PAYMENT_SIM_TOKEN, "restored", 200)

        validator = Validator.objects.create(stop_id=uuid.uuid4(), code="AUTH-" + uuid.uuid4().hex[:12])
        ticket = Ticket.objects.filter(status=Ticket.Status.ISSUED).first()
        assert ticket is not None, "VALIDATOR_SETUP: no purchased ticket"
        key = str(uuid.uuid4())
        args = {
            "ticket_id": str(ticket.id),
            "validator_id": str(validator.id),
            "idempotency_key": key,
            "used_at": datetime.now(UTC).isoformat(),
        }

        def validate(token: str, phase: str, missing_header: bool = False) -> None:
            with ValidatorSimClient("http://ticketing-api:8000", token=token) as client:
                client._client.headers["Host"] = "localhost"
                statuses = []
                client._client.event_hooks["response"] = [lambda response: statuses.append(response.status_code)]
                if missing_header:
                    client._client.event_hooks["request"] = [lambda request: request.headers.pop("Authorization")]
                before = ValidationAttempt.objects.count()
                if phase in {"authorised", "restored"}:
                    result = client.validate_ticket(**args)
                    assert statuses == [200] and result["result"] == "ACCEPTED", (
                        "VALIDATOR_AUTH: valid identity not accepted"
                    )
                else:
                    try:
                        client.validate_ticket(**args)
                    except AuthenticationError:
                        assert statuses == [401], "VALIDATOR_AUTH: rejection was not HTTP authentication"
                    else:
                        raise AssertionError("VALIDATOR_AUTH: unauthorised identity accepted")
                    assert ValidationAttempt.objects.count() == before, "VALIDATOR_AUTH: denied call wrote state"
                observations.append({"interface": "validator", "phase": phase, "status": statuses[0]})

        validate(settings.VALIDATOR_TOKEN, "authorised")
        for phase, token in [
            ("invalid", "invalid-disposable-credential"),
            ("wrong-service-group", settings.PAYMENT_SIM_TOKEN),
            *human_tokens,
        ]:
            validate(token, phase)
        validate(settings.VALIDATOR_TOKEN, "missing", missing_header=True)
        validate(settings.VALIDATOR_TOKEN, "restored")
        assert ValidationAttempt.objects.filter(validator=validator).count() == 1, (
            "VALIDATOR_AUTH: restoration duplicated effect"
        )
        # A validator credential cannot act as a human purchaser/staff member.
        for path in ("/api/ticketing/v1/purchases", "/api/ticketing/v1/staff/ticket-types"):
            response = http.post(
                "http://ticketing-api:8000" + path,
                json={},
                headers={"Authorization": f"Bearer {settings.VALIDATOR_TOKEN}"},
            )
            assert response.status_code == 401, "VALIDATOR_AUTH: device identity escaped its operations"

    logging.getLogger("pika").setLevel(logging.CRITICAL)
    for phase, password, vhost in (
        ("authorised", settings.RABBITMQ_PASSWORD, settings.RABBITMQ_VHOST),
        ("invalid", "invalid-disposable-credential", settings.RABBITMQ_VHOST),
        ("unauthorised-vhost", settings.RABBITMQ_PASSWORD, "/met116-unprovisioned"),
        ("restored", settings.RABBITMQ_PASSWORD, settings.RABBITMQ_VHOST),
    ):
        try:
            connection = pika.BlockingConnection(
                pika.ConnectionParameters(
                    host=settings.RABBITMQ_HOST,
                    port=settings.RABBITMQ_PORT,
                    virtual_host=vhost,
                    credentials=pika.PlainCredentials(settings.RABBITMQ_USER, password),
                    socket_timeout=5,
                    stack_timeout=10,
                    connection_attempts=1,
                )
            )
        except pika.exceptions.ProbableAuthenticationError:
            assert phase == "invalid", "AMQP_AUTH: unexpected authentication failure"
            observations.append({"interface": "amqp", "phase": phase, "result": "authentication-rejected"})
        except pika.exceptions.ProbableAccessDeniedError:
            assert phase == "unauthorised-vhost", "AMQP_AUTH: unexpected vhost denial"
            observations.append({"interface": "amqp", "phase": phase, "result": "vhost-access-rejected"})
        else:
            connection.close()
            assert phase in {"authorised", "restored"}, "AMQP_AUTH: invalid credential or vhost was accepted"
            observations.append({"interface": "amqp", "phase": phase, "result": "connected"})
    return {"result": "passed", "case": "auth", "observations": observations}
