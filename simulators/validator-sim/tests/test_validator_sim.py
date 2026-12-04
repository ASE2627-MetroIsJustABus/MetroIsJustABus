import json
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from metro_common.correlation import HEADER as CORRELATION_HEADER

from validator_sim import cli
from validator_sim.client import ApiRequestError, AuthenticationError, ValidatorSimClient
from validator_sim.scenarios import run_entrance_validation_scenario


class _FakeTicketingTransport:
    """In-memory HTTP transport stub simulating ticketing-service validation intake."""

    def __init__(self, *, known_ticket_id: str, known_validator_id: str, stop_id: str) -> None:
        self.calls: list[dict[str, Any]] = []
        self._known_ticket_id = known_ticket_id
        self._known_validator_id = known_validator_id
        self._stop_id = stop_id

    def handler(self, request: httpx.Request) -> httpx.Response:
        """Handle simulated POST /api/ticketing/v1/validations requests."""
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        self.calls.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if request.headers.get("authorization") != "Bearer sim-device-token":
            return httpx.Response(401, json={"error": {"code": "NOT_AUTHENTICATED", "message": "Unauthorized"}})
        if body.get("validatorId") != self._known_validator_id:
            return httpx.Response(
                404,
                json={"error": {"code": "VALIDATOR_NOT_FOUND", "message": "This validator was not found."}},
            )
        is_known_ticket = body.get("ticketId") == self._known_ticket_id
        return httpx.Response(
            200,
            json={
                "attemptId": str(uuid.uuid4()),
                "result": "ACCEPTED" if is_known_ticket else "REJECTED",
                "reason": None if is_known_ticket else "UNKNOWN_TICKET",
                "ticketId": body["ticketId"],
                "validatorId": body["validatorId"],
                "stopId": self._stop_id,
                "usedAt": body["usedAt"],
                "decidedAt": datetime.now(UTC).isoformat(),
            },
        )


@pytest.mark.unit
@pytest.mark.req("FR-040")
def test_entrance_validation_scenario_omits_line_and_trip_ids() -> None:
    ticket_id = str(uuid.uuid4())
    validator_id = str(uuid.uuid4())
    stop_id = str(uuid.uuid4())
    fake = _FakeTicketingTransport(
        known_ticket_id=ticket_id,
        known_validator_id=validator_id,
        stop_id=stop_id,
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="sim-device-token",
        transport=httpx.MockTransport(fake.handler),
        correlation_id="corr-val-1",
    )

    report = run_entrance_validation_scenario(client, ticket_id=ticket_id, validator_id=validator_id)

    assert report.valid_response["result"] == "ACCEPTED"
    assert report.valid_response["stopId"] == stop_id
    assert report.unknown_ticket_response["result"] == "REJECTED"
    assert report.unknown_ticket_response["reason"] == "UNKNOWN_TICKET"
    assert report.unknown_validator_error_code == "VALIDATOR_NOT_FOUND"
    for call in fake.calls:
        assert set(call["body"].keys()) == {"ticketId", "validatorId", "usedAt"}
        assert call["headers"][CORRELATION_HEADER.lower()] == "corr-val-1"


@pytest.mark.unit
@pytest.mark.req("FR-040")
def test_client_raises_authentication_error_on_401() -> None:
    fake = _FakeTicketingTransport(
        known_ticket_id=str(uuid.uuid4()),
        known_validator_id=str(uuid.uuid4()),
        stop_id=str(uuid.uuid4()),
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="wrong-token",
        transport=httpx.MockTransport(fake.handler),
    )

    with pytest.raises(AuthenticationError):
        client.validate_ticket(ticket_id=str(uuid.uuid4()), validator_id=str(uuid.uuid4()))


@pytest.mark.unit
@pytest.mark.req("FR-040")
def test_client_raises_api_request_error_on_unknown_validator() -> None:
    fake = _FakeTicketingTransport(
        known_ticket_id=str(uuid.uuid4()),
        known_validator_id=str(uuid.uuid4()),
        stop_id=str(uuid.uuid4()),
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="sim-device-token",
        transport=httpx.MockTransport(fake.handler),
    )

    with pytest.raises(ApiRequestError) as exc_info:
        client.validate_ticket(ticket_id=str(uuid.uuid4()), validator_id=str(uuid.uuid4()))
    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "VALIDATOR_NOT_FOUND"


@pytest.mark.unit
@pytest.mark.req("FR-040")
def test_cli_validate_outputs_json_with_derived_stop(capsys: pytest.CaptureFixture[str]) -> None:
    ticket_id = str(uuid.uuid4())
    validator_id = str(uuid.uuid4())
    stop_id = str(uuid.uuid4())
    fake = _FakeTicketingTransport(
        known_ticket_id=ticket_id,
        known_validator_id=validator_id,
        stop_id=stop_id,
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="sim-device-token",
        transport=httpx.MockTransport(fake.handler),
    )

    exit_code = cli.main(
        ["validate", "--ticket-id", ticket_id, "--validator-id", validator_id],
        client=client,
    )

    assert exit_code == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    assert stdout_payload["result"] == "ACCEPTED"
    assert stdout_payload["stopId"] == stop_id


@pytest.mark.unit
@pytest.mark.req("E2E-03", "FR-045")
def test_client_forwards_optional_idempotency_key_header() -> None:
    ticket_id = str(uuid.uuid4())
    validator_id = str(uuid.uuid4())
    idem_key = str(uuid.uuid4())
    fake = _FakeTicketingTransport(
        known_ticket_id=ticket_id,
        known_validator_id=validator_id,
        stop_id=str(uuid.uuid4()),
    )
    client = ValidatorSimClient(
        "http://ticketing.test",
        token="sim-device-token",
        transport=httpx.MockTransport(fake.handler),
    )

    client.validate_ticket(ticket_id=ticket_id, validator_id=validator_id, idempotency_key=idem_key)

    assert len(fake.calls) == 1
    assert fake.calls[0]["headers"]["idempotency-key"] == idem_key
