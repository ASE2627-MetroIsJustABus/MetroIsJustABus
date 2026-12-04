"""Validation request intake, stop derivation, and validity evaluation services (FR-040, FR-041, A-05, A-13)."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db import transaction

from common.clock import Clock, default_clock
from tickets import selectors
from tickets.exceptions import ValidatorInactive, ValidatorNotFound
from tickets.models import Ticket, ValidationAttempt, Validator
from tickets.validity import TicketValidityContext, ValidationDecision, evaluate_ticket_validity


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


def build_validity_context(ticket: Ticket | None, *, stop_id: uuid.UUID | None = None) -> TicketValidityContext:
    """Build a pure validity context from ticket state, terms snapshot, validation history, and stop."""
    if ticket is None:
        return TicketValidityContext(exists=False, stop_id=str(stop_id) if stop_id is not None else None)
    return TicketValidityContext(
        exists=True,
        status=ticket.status,
        terms=ticket.terms_snapshot,
        remaining_journeys=ticket.remaining_journeys,
        activated_at=ticket.activated_at,
        valid_until=ticket.valid_until,
        accepted_validation_count=selectors.count_accepted_validations(ticket),
        first_accepted_at=selectors.get_first_accepted_validation_time(ticket),
        stop_id=str(stop_id) if stop_id is not None else None,
    )


def evaluate_validation_decision(
    ticket: Ticket | None,
    *,
    stop_id: uuid.UUID,
    at_time: datetime,
) -> ValidationDecision:
    """Evaluate whether a ticket is valid at the derived stop and authoritative timestamp (FR-041, FR-042)."""
    context = build_validity_context(ticket, stop_id=stop_id)
    return evaluate_ticket_validity(context, at_time)


def is_accepted_decision(decision: ValidationDecision) -> bool:
    """Return True when the validation decision is ACCEPTED rather than REJECTED (FR-042)."""
    return decision.result == ValidationAttempt.Result.ACCEPTED


def build_validation_outcome(
    *,
    attempt_id: uuid.UUID,
    result: str,
    reason: str | None,
    ticket_id: uuid.UUID,
    validator_id: uuid.UUID,
    stop_id: uuid.UUID,
    used_at: datetime,
    decided_at: datetime,
) -> ValidationOutcome:
    """Construct an immutable ValidationOutcome from the decision and request context (FR-040, FR-043)."""
    return ValidationOutcome(
        attempt_id=attempt_id,
        result=result,
        reason=reason,
        ticket_id=ticket_id,
        validator_id=validator_id,
        stop_id=stop_id,
        used_at=used_at,
        decided_at=decided_at,
    )


def persist_validation_attempt(
    *,
    attempt_id: uuid.UUID,
    validator: Validator,
    stop_id: uuid.UUID,
    presented_ticket_id: uuid.UUID,
    ticket: Ticket | None,
    result: str,
    reason: str | None,
    used_at: datetime,
    decided_at: datetime,
    response_payload: dict[str, Any],
) -> ValidationAttempt:
    """Insert an append-only ValidationAttempt record into the authoritative store (FR-043)."""
    return ValidationAttempt.objects.create(
        id=attempt_id,
        validator=validator,
        stop_id=stop_id,
        presented_ticket_id=presented_ticket_id,
        ticket=ticket,
        result=result,
        reason=reason,
        decided_at=decided_at,
        device_time=used_at,
        response=response_payload,
    )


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
    """Build the validation outcome and persist the corresponding attempt record (FR-040, FR-043)."""
    attempt_id = uuid.uuid4()
    outcome = build_validation_outcome(
        attempt_id=attempt_id,
        result=result,
        reason=reason,
        ticket_id=presented_ticket_id,
        validator_id=validator.id,
        stop_id=stop_id,
        used_at=used_at,
        decided_at=decided_at,
    )
    return persist_validation_attempt(
        attempt_id=attempt_id,
        validator=validator,
        stop_id=stop_id,
        presented_ticket_id=presented_ticket_id,
        ticket=ticket,
        result=result,
        reason=reason,
        used_at=used_at,
        decided_at=decided_at,
        response_payload=outcome.to_dict(),
    )


@transaction.atomic
def accept_validation_request(
    data: ValidationInput,
    *,
    now: datetime | None = None,
    clock: Clock = default_clock,
) -> ValidationOutcome:
    """Accept an entrance validation request, evaluate validity, and record the attempt (FR-040, FR-041, FR-043)."""
    validator = require_active_validator(data.validator_id)
    stop_id = derive_stop_id(validator)
    ticket = selectors.get_ticket_by_id(data.ticket_id)
    decided_at = now or clock.now()
    decision = evaluate_validation_decision(ticket, stop_id=stop_id, at_time=decided_at)
    # Rejected attempts never mutate ticket entitlement or lifecycle state (FR-042).
    attempt = record_validation_attempt(
        validator=validator,
        stop_id=stop_id,
        presented_ticket_id=data.ticket_id,
        ticket=ticket,
        result=decision.result,
        reason=decision.reason,
        used_at=data.used_at,
        decided_at=decided_at,
    )
    return build_validation_outcome(
        attempt_id=attempt.id,
        result=decision.result,
        reason=decision.reason,
        ticket_id=data.ticket_id,
        validator_id=validator.id,
        stop_id=stop_id,
        used_at=data.used_at,
        decided_at=decided_at,
    )
