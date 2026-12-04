"""Validation request intake, stop derivation, and validity evaluation services (FR-040, FR-041, A-05, A-13)."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from metro_common.correlation import get_correlation_id

from common.clock import Clock, default_clock
from tickets import selectors
from tickets.exceptions import ValidatorInactive, ValidatorNotFound
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator
from tickets.validity import (
    TicketValidityContext,
    ValidationDecision,
    evaluate_ticket_validity,
    normalize_utc_datetime,
)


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


def resolve_correlation_id() -> str:
    """Return the active request correlation ID, or generate one when running outside HTTP middleware (NFR-070)."""
    return get_correlation_id() or str(uuid.uuid4())


def compute_next_remaining_journeys(ticket: Ticket) -> int | None:
    """Decrement remaining journeys by one for journey-limited tickets, or return None for unlimited passes (FR-044)."""
    if ticket.remaining_journeys is not None:
        return max(0, ticket.remaining_journeys - 1)
    terms = ticket.terms_snapshot if isinstance(ticket.terms_snapshot, dict) else {}
    permitted = terms.get("journeys")
    if permitted is not None:
        return max(0, int(permitted) - 1)
    return None


def compute_activation_window(ticket: Ticket, decided_at: datetime) -> tuple[datetime, datetime | None]:
    """Determine activated_at and valid_until after a successful validation (FR-044)."""
    activated_at = ticket.activated_at or decided_at
    valid_until = ticket.valid_until
    terms = ticket.terms_snapshot if isinstance(ticket.terms_snapshot, dict) else {}
    period_minutes = terms.get("period_minutes")
    if valid_until is None and period_minutes is not None:
        period_end = decided_at + timedelta(minutes=int(period_minutes))
        absolute_expiry = normalize_utc_datetime(terms.get("expires_at"))
        valid_until = min(period_end, absolute_expiry) if absolute_expiry is not None else period_end
    return activated_at, valid_until


def compute_next_ticket_status(remaining_journeys: int | None) -> str:
    """Determine the target ticket status after a successful validation (FR-044)."""
    if remaining_journeys is not None and remaining_journeys <= 0:
        return Ticket.Status.USED_UP
    return Ticket.Status.ACTIVE


def record_ticket_state_change(
    *,
    ticket: Ticket,
    from_status: str,
    to_status: str,
    correlation_id: str,
) -> TicketStateChange | None:
    """Persist an append-only TicketStateChange row when a validation transitions ticket status (FR-044)."""
    if from_status == to_status:
        return None
    return TicketStateChange.objects.create(
        ticket=ticket,
        from_status=from_status,
        to_status=to_status,
        reason=TicketStateChange.Reason.VALIDATION,
        correlation_id=correlation_id,
    )


def apply_successful_validation_state(
    ticket: Ticket,
    *,
    decided_at: datetime,
    correlation_id: str,
) -> Ticket:
    """Update ticket entitlement, lifecycle timestamps, and state history after an accepted validation (FR-044)."""
    from_status = ticket.status
    remaining_journeys = compute_next_remaining_journeys(ticket)
    activated_at, valid_until = compute_activation_window(ticket, decided_at)
    to_status = compute_next_ticket_status(remaining_journeys)

    ticket.status = to_status
    ticket.remaining_journeys = remaining_journeys
    ticket.activated_at = activated_at
    ticket.valid_until = valid_until
    ticket.version += 1
    ticket.save(update_fields=["status", "remaining_journeys", "activated_at", "valid_until", "version", "updated_at"])

    record_ticket_state_change(
        ticket=ticket,
        from_status=from_status,
        to_status=to_status,
        correlation_id=correlation_id,
    )
    return ticket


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
    # Persist the attempt and any ticket state update inside the same transaction so they cannot disagree (FR-044).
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
    if ticket is not None and is_accepted_decision(decision):
        apply_successful_validation_state(
            ticket,
            decided_at=decided_at,
            correlation_id=resolve_correlation_id(),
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
