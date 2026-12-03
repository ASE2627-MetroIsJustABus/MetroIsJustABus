"""Validation request intake and stop derivation services (FR-040, A-05, A-13)."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db import transaction

from common.clock import Clock, default_clock
from tickets import selectors
from tickets.exceptions import ValidatorInactive, ValidatorNotFound
from tickets.models import Ticket, ValidationAttempt, Validator


@dataclass(frozen=True)
class ValidationInput:
    """Entrance validation request payload without line or trip context (A-13)."""

    ticket_id: uuid.UUID
    validator_id: uuid.UUID
    used_at: datetime


@dataclass(frozen=True)
class ValidationOutcome:
    """Result of accepting and recording a validation request (FR-040)."""

    attempt_id: uuid.UUID
    result: str
    reason: str | None
    ticket_id: uuid.UUID
    validator_id: uuid.UUID
    stop_id: uuid.UUID
    used_at: datetime
    decided_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Serialize the validation outcome to the API JSON shape."""
        return {
            "attemptId": str(self.attempt_id),
            "result": self.result,
            "reason": self.reason,
            "ticketId": str(self.ticket_id),
            "validatorId": str(self.validator_id),
            "stopId": str(self.stop_id),
            "usedAt": self.used_at.isoformat(),
            "decidedAt": self.decided_at.isoformat(),
        }


def require_active_validator(validator_id: uuid.UUID) -> Validator:
    """Fetch an active validator by ID or raise a domain error if missing or inactive."""
    validator = selectors.get_validator(validator_id)
    if validator is None:
        raise ValidatorNotFound()
    if validator.status != Validator.Status.ACTIVE:
        raise ValidatorInactive()
    return validator


def derive_stop_id(validator: Validator) -> uuid.UUID:
    """Derive the stop identifier from the fixed entrance validator (FR-040, A-05)."""
    return validator.stop_id


def evaluate_ticket_presence(ticket: Ticket | None) -> tuple[str, str | None]:
    """Return initial intake decision based on whether the presented ticket exists."""
    if ticket is None:
        return ValidationAttempt.Result.REJECTED, ValidationAttempt.Reason.UNKNOWN_TICKET
    return ValidationAttempt.Result.ACCEPTED, None


def record_validation_attempt(
    *,
    validator: Validator,
    stop_id: uuid.UUID,
    presented_ticket_id: uuid.UUID,
    ticket: Ticket | None,
    result: str,
    reason: str | None,
    used_at: datetime,
    decided_at: datetime,
) -> ValidationAttempt:
    """Persist an append-only validation attempt with the derived stop and timestamps."""
    attempt = ValidationAttempt.objects.create(
        validator=validator,
        stop_id=stop_id,
        presented_ticket_id=presented_ticket_id,
        ticket=ticket,
        result=result,
        reason=reason,
        decided_at=decided_at,
        device_time=used_at,
    )
    outcome = ValidationOutcome(
        attempt_id=attempt.id,
        result=result,
        reason=reason,
        ticket_id=presented_ticket_id,
        validator_id=validator.id,
        stop_id=stop_id,
        used_at=used_at,
        decided_at=decided_at,
    )
    attempt.response = outcome.to_dict()
    attempt.save(update_fields=["response", "updated_at"])
    return attempt


@transaction.atomic
def accept_validation_request(
    data: ValidationInput,
    *,
    now: datetime | None = None,
    clock: Clock = default_clock,
) -> ValidationOutcome:
    """Accept an entrance validation request, derive the stop, and record the attempt."""
    validator = require_active_validator(data.validator_id)
    stop_id = derive_stop_id(validator)
    ticket = selectors.get_ticket_by_id(data.ticket_id)
    result, reason = evaluate_ticket_presence(ticket)
    decided_at = now or clock.now()
    attempt = record_validation_attempt(
        validator=validator,
        stop_id=stop_id,
        presented_ticket_id=data.ticket_id,
        ticket=ticket,
        result=result,
        reason=reason,
        used_at=data.used_at,
        decided_at=decided_at,
    )
    return ValidationOutcome(
        attempt_id=attempt.id,
        result=result,
        reason=reason,
        ticket_id=data.ticket_id,
        validator_id=validator.id,
        stop_id=stop_id,
        used_at=data.used_at,
        decided_at=decided_at,
    )
