"""Reusable entrance-validation scenarios exercising FR-040, A-05, and A-13."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from validator_sim.client import ApiRequestError, ValidatorSimClient


@dataclass(frozen=True)
class ValidationScenarioReport:
    """Summary of an entrance-validation scenario run."""

    valid_response: dict[str, Any]
    unknown_ticket_response: dict[str, Any]
    unknown_validator_error_code: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize the scenario report to a JSON-friendly dictionary."""
        return {
            "validResponse": self.valid_response,
            "unknownTicketResponse": self.unknown_ticket_response,
            "unknownValidatorErrorCode": self.unknown_validator_error_code,
        }


def run_entrance_validation_scenario(
    client: ValidatorSimClient,
    *,
    ticket_id: str,
    validator_id: str,
    used_at: datetime | None = None,
) -> ValidationScenarioReport:
    """Exercise valid, unknown-ticket, and unknown-validator entrance requests."""
    timestamp = used_at or datetime.now(UTC)
    valid_response = client.validate_ticket(
        ticket_id=ticket_id,
        validator_id=validator_id,
        used_at=timestamp,
    )
    unknown_ticket_response = client.validate_ticket(
        ticket_id=str(uuid.uuid4()),
        validator_id=validator_id,
        used_at=timestamp,
    )
    unknown_validator_code = ""
    try:
        client.validate_ticket(
            ticket_id=ticket_id,
            validator_id=str(uuid.uuid4()),
            used_at=timestamp,
        )
    except ApiRequestError as exc:
        unknown_validator_code = exc.code

    return ValidationScenarioReport(
        valid_response=valid_response,
        unknown_ticket_response=unknown_ticket_response,
        unknown_validator_error_code=unknown_validator_code,
    )
