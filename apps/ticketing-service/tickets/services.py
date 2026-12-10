"""Validation request intake, stop derivation, and validity evaluation services (FR-040, FR-041, A-05, A-13)."""

import hashlib
import json
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db import IntegrityError, transaction
from metro_common.correlation import get_correlation_id
from metro_common.events import EventEnvelope, TicketValidatedV1

from common.clock import Clock, default_clock
from outbox.services import enqueue
from tickets import selectors
from tickets.exceptions import ValidationIdempotencyKeyReused, ValidatorInactive, ValidatorNotFound
from tickets.lifecycle import record_state_change, validate_transition
from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator
from tickets.validity import (
    TicketValidityContext,
    ValidationDecision,
    compute_effective_remaining_journeys,
    compute_effective_valid_until,
    evaluate_ticket_validity,
    is_ticket_expired,
    normalize_utc_datetime,
)


@dataclass(frozen=True)
class ValidationInput:
    """Entrance validation request payload without line or trip context (A-13)."""

    ticket_id: uuid.UUID
    validator_id: uuid.UUID
    used_at: datetime
    idempotency_key: uuid.UUID | None = None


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
    """Validate and persist an append-only TicketStateChange row on validation status change (FR-035, FR-044)."""
    if from_status == to_status:
        return None
    return record_state_change(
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
    """Update ticket entitlement, lifecycle timestamps, and state history after an accepted validation (FR-035, FR-044)."""
    from_status = ticket.status
    remaining_journeys = compute_next_remaining_journeys(ticket)
    activated_at, valid_until = compute_activation_window(ticket, decided_at)
    to_status = compute_next_ticket_status(remaining_journeys)

    # Enforce explicit lifecycle transitions before mutating any ticket fields (FR-035).
    if from_status != to_status or from_status != Ticket.Status.ACTIVE:
        validate_transition(from_status, to_status)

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


def build_validation_idempotency_payload(ticket_id: uuid.UUID) -> dict[str, str]:
    """Build the idempotency payload from ticketId only, excluding deviceTime (FR-045, TV-REQ-06)."""
    return {"ticketId": str(ticket_id)}


def hash_canonical_payload(payload: dict[str, str]) -> str:
    """Serialize a payload as deterministic compact JSON and return its SHA-256 hex digest."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_validation_payload_hash(data: ValidationInput) -> str:
    """Compute the SHA-256 idempotency fingerprint for a validation request from ticketId only (FR-045)."""
    return hash_canonical_payload(build_validation_idempotency_payload(data.ticket_id))


def outcome_from_attempt(attempt: ValidationAttempt) -> ValidationOutcome:
    """Reconstruct a ValidationOutcome from a persisted ValidationAttempt record (FR-045)."""
    assert attempt.validator_id is not None and attempt.stop_id is not None
    ticket_id = attempt.presented_ticket_id or attempt.ticket_id
    assert ticket_id is not None
    used_at = attempt.device_time or attempt.decided_at
    return ValidationOutcome(
        attempt_id=attempt.id,
        result=attempt.result,
        reason=attempt.reason,
        ticket_id=ticket_id,
        validator_id=attempt.validator_id,
        stop_id=attempt.stop_id,
        used_at=used_at,
        decided_at=attempt.decided_at,
    )


def resolve_existing_validation(attempt: ValidationAttempt, payload_hash: str) -> ValidationOutcome:
    """Return the recorded outcome for a duplicate retry, or raise 409 if the payload differs (FR-045)."""
    if attempt.payload_hash != payload_hash:
        raise ValidationIdempotencyKeyReused()
    return outcome_from_attempt(attempt)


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
    idempotency_key: uuid.UUID | None = None,
    payload_hash: str | None = None,
) -> ValidationAttempt:
    """Insert an append-only ValidationAttempt record into the authoritative store (FR-043, FR-045)."""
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
        idempotency_key=idempotency_key,
        payload_hash=payload_hash,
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
    idempotency_key: uuid.UUID | None = None,
    payload_hash: str | None = None,
) -> ValidationAttempt:
    """Build the validation outcome and persist the corresponding attempt record (FR-040, FR-043, FR-045)."""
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
        idempotency_key=idempotency_key,
        payload_hash=payload_hash,
    )


TICKET_VALIDATED_PRODUCER = "ticketing-service"
TICKET_VALIDATED_NAMESPACE = uuid.UUID("7f4c8d10-3a9b-4e6c-8e1a-12d4b5f6c789")


def _ticket_validated_envelope(
    attempt: ValidationAttempt,
    *,
    validator_id: uuid.UUID,
    stop_id: uuid.UUID,
    decided_at: datetime,
    correlation_id: str,
) -> EventEnvelope:
    """Build anonymized TicketValidated v1 envelope without ticketId or passengerId (D-08, FR-051, A-03)."""
    payload = TicketValidatedV1(
        validation_id=attempt.id,
        validator_id=validator_id,
        stop_id=stop_id,
        validated_at=decided_at,
    )
    return EventEnvelope(
        event_id=uuid.uuid5(TICKET_VALIDATED_NAMESPACE, f"TicketValidated:{attempt.id}"),
        type=TicketValidatedV1.TYPE,
        version=TicketValidatedV1.VERSION,
        producer=TICKET_VALIDATED_PRODUCER,
        occurred_at=decided_at,
        correlation_id=correlation_id,
        payload=payload.model_dump(mode="json", by_alias=True),
    )


def process_validation_transaction(
    data: ValidationInput,
    *,
    validator: Validator,
    stop_id: uuid.UUID,
    decided_at: datetime,
    payload_hash: str | None,
) -> ValidationOutcome:
    """Lock the ticket row, evaluate validity, record the attempt, and update state atomically (FR-044, FR-046)."""
    with transaction.atomic():
        ticket = selectors.get_ticket_for_validation(data.ticket_id)
        decision = evaluate_validation_decision(ticket, stop_id=stop_id, at_time=decided_at)
        # Persist the attempt and any ticket state update inside the same transaction (FR-044).
        attempt = record_validation_attempt(
            validator=validator,
            stop_id=stop_id,
            presented_ticket_id=data.ticket_id,
            ticket=ticket,
            result=decision.result,
            reason=decision.reason,
            used_at=data.used_at,
            decided_at=decided_at,
            idempotency_key=data.idempotency_key,
            payload_hash=payload_hash,
        )
        if ticket is not None and is_accepted_decision(decision):
            correlation_id = resolve_correlation_id()
            apply_successful_validation_state(
                ticket,
                decided_at=decided_at,
                correlation_id=correlation_id,
            )
            enqueue(
                envelope=_ticket_validated_envelope(
                    attempt,
                    validator_id=validator.id,
                    stop_id=stop_id,
                    decided_at=decided_at,
                    correlation_id=correlation_id,
                ),
                routing_key=TicketValidatedV1.ROUTING_KEY,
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


@dataclass(frozen=True)
class TicketConsistencyReport:
    """Reconciliation snapshot comparing ticket entitlement state with accepted validation records (NFR-030)."""

    ticket_id: uuid.UUID
    status: str
    remaining_journeys: int | None
    accepted_validations: int
    expected_remaining_journeys: int | None
    is_consistent: bool


def compute_expected_remaining_journeys(ticket: Ticket, accepted_count: int) -> int | None:
    """Calculate expected remaining journeys from immutable ticket terms and accepted validation count (NFR-030)."""
    terms = ticket.terms_snapshot if isinstance(ticket.terms_snapshot, dict) else {}
    permitted = terms.get("journeys")
    if permitted is None:
        return None
    return int(permitted) - accepted_count


def is_ticket_state_consistent(
    ticket: Ticket,
    *,
    accepted_count: int,
    expected_remaining: int | None,
) -> bool:
    """Return True when ticket status, remaining journeys, and activation agree with accepted records (NFR-030)."""
    if expected_remaining is not None:
        if expected_remaining < 0 or ticket.remaining_journeys != expected_remaining:
            return False
        if expected_remaining == 0 and ticket.status != Ticket.Status.USED_UP:
            return False
    if accepted_count > 0 and ticket.activated_at is None:
        return False
    if accepted_count == 0 and ticket.status == Ticket.Status.ISSUED and ticket.activated_at is not None:
        return False
    return True


def reconcile_ticket_consistency(ticket_id: uuid.UUID) -> TicketConsistencyReport:
    """Reconcile a ticket's persisted entitlement state against its authoritative validation records (NFR-030)."""
    ticket = selectors.get_ticket_by_id(ticket_id)
    assert ticket is not None, f"Ticket {ticket_id} does not exist"
    accepted_count = selectors.count_accepted_validations(ticket)
    expected_remaining = compute_expected_remaining_journeys(ticket, accepted_count)
    consistent = is_ticket_state_consistent(
        ticket,
        accepted_count=accepted_count,
        expected_remaining=expected_remaining,
    )
    return TicketConsistencyReport(
        ticket_id=ticket.id,
        status=ticket.status,
        remaining_journeys=ticket.remaining_journeys,
        accepted_validations=accepted_count,
        expected_remaining_journeys=expected_remaining,
        is_consistent=consistent,
    )


@dataclass(frozen=True)
class FailedValidationAuditEntry:
    """Structured audit record explaining why a validation attempt was rejected (FR-047)."""

    attempt_id: uuid.UUID
    presented_ticket_id: uuid.UUID | None
    ticket_id: uuid.UUID | None
    ticket_status: str | None
    remaining_journeys: int | None
    validator_id: uuid.UUID | None
    validator_code: str | None
    stop_id: uuid.UUID | None
    reason: str | None
    used_at: datetime | None
    decided_at: datetime


def build_failed_validation_audit_entry(attempt: ValidationAttempt) -> FailedValidationAuditEntry:
    """Convert a rejected ValidationAttempt into a staff audit entry with failure context (FR-047)."""
    ticket = attempt.ticket
    validator = attempt.validator
    return FailedValidationAuditEntry(
        attempt_id=attempt.id,
        presented_ticket_id=attempt.presented_ticket_id,
        ticket_id=attempt.ticket_id,
        ticket_status=ticket.status if ticket is not None else None,
        remaining_journeys=ticket.remaining_journeys if ticket is not None else None,
        validator_id=attempt.validator_id,
        validator_code=validator.code if validator is not None else None,
        stop_id=attempt.stop_id,
        reason=attempt.reason,
        used_at=attempt.device_time,
        decided_at=attempt.decided_at,
    )


def list_failed_validation_audit_entries(
    *,
    reason: str | None = None,
    stop_id: uuid.UUID | None = None,
    validator_id: uuid.UUID | None = None,
    ticket_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[FailedValidationAuditEntry]:
    """Query rejected validation attempts and return structured audit entries for staff analysis (FR-047)."""
    attempts = selectors.list_failed_validations(
        reason=reason,
        stop_id=stop_id,
        validator_id=validator_id,
        ticket_id=ticket_id,
        since=since,
        until=until,
    )
    return [build_failed_validation_audit_entry(attempt) for attempt in attempts]


def summarize_failed_validations(
    *,
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, int]:
    """Count rejected validation attempts grouped by failure reason, excluding accepted attempts (FR-047)."""
    attempts = selectors.list_failed_validations(since=since, until=until)
    counts = Counter(attempt.reason or "UNKNOWN" for attempt in attempts)
    return dict(counts)


@dataclass(frozen=True)
class ValidationActivityFilter:
    """Filter criteria for staff ticket usage and validation activity queries (FR-082)."""

    start: datetime | None = None
    end: datetime | None = None
    stop_id: uuid.UUID | None = None
    validator_id: uuid.UUID | None = None
    ticket_type_id: uuid.UUID | None = None
    ticket_type_code: str | None = None
    result: str | None = None


@dataclass(frozen=True)
class ValidationActivityRecord:
    """Staff-facing validation activity entry without fabricated line or trip fields (FR-082, A-13)."""

    attempt_id: uuid.UUID
    result: str
    reason: str | None
    decided_at: datetime
    used_at: datetime | None
    stop_id: uuid.UUID | None
    validator_id: uuid.UUID | None
    validator_code: str | None
    ticket_id: uuid.UUID | None
    presented_ticket_id: uuid.UUID | None
    ticket_type_id: uuid.UUID | None
    ticket_type_code: str | None


@dataclass(frozen=True)
class ValidationActivitySummary:
    """Aggregated validation activity counts matching a filter scope without line/trip stats (FR-082, A-13)."""

    total_attempts: int
    accepted_count: int
    rejected_count: int
    by_reason: dict[str, int]
    by_ticket_type_code: dict[str, int]
    by_stop_id: dict[str, int]


def build_validation_activity_record(attempt: ValidationAttempt) -> ValidationActivityRecord:
    """Map a ValidationAttempt model instance to a ValidationActivityRecord without line/trip data (FR-082)."""
    ticket = attempt.ticket
    ticket_type = ticket.ticket_type if ticket is not None else None
    validator = attempt.validator
    return ValidationActivityRecord(
        attempt_id=attempt.id,
        result=attempt.result,
        reason=attempt.reason,
        decided_at=attempt.decided_at,
        used_at=attempt.device_time,
        stop_id=attempt.stop_id,
        validator_id=attempt.validator_id,
        validator_code=validator.code if validator is not None else None,
        ticket_id=attempt.ticket_id,
        presented_ticket_id=attempt.presented_ticket_id,
        ticket_type_id=ticket_type.id if ticket_type is not None else None,
        ticket_type_code=ticket_type.code if ticket_type is not None else None,
    )


def query_validation_activity(filters: ValidationActivityFilter) -> list[ValidationActivityRecord]:
    """Query ticket usage and validation activity matching individual or combined staff filters (FR-082)."""
    attempts = selectors.list_validation_activity(
        start=filters.start,
        end=filters.end,
        stop_id=filters.stop_id,
        validator_id=filters.validator_id,
        ticket_type_id=filters.ticket_type_id,
        ticket_type_code=filters.ticket_type_code,
        result=filters.result,
    )
    return [build_validation_activity_record(attempt) for attempt in attempts]


def summarize_validation_activity(filters: ValidationActivityFilter) -> ValidationActivitySummary:
    """Aggregate accepted/rejected counts, reasons, ticket types, and stops for a filter scope (FR-082)."""
    records = query_validation_activity(filters)
    accepted_count = sum(1 for r in records if r.result == ValidationAttempt.Result.ACCEPTED)
    rejected_count = sum(1 for r in records if r.result == ValidationAttempt.Result.REJECTED)
    by_reason = dict(Counter(r.reason for r in records if r.reason is not None))
    by_ticket_type_code = dict(Counter(r.ticket_type_code for r in records if r.ticket_type_code is not None))
    by_stop_id = dict(Counter(str(r.stop_id) for r in records if r.stop_id is not None))
    return ValidationActivitySummary(
        total_attempts=len(records),
        accepted_count=accepted_count,
        rejected_count=rejected_count,
        by_reason=by_reason,
        by_ticket_type_code=by_ticket_type_code,
        by_stop_id=by_stop_id,
    )


def accept_validation_request(
    data: ValidationInput,
    *,
    now: datetime | None = None,
    clock: Clock = default_clock,
) -> ValidationOutcome:
    """Accept an entrance validation request idempotently, evaluate validity, and update state (FR-040–FR-046)."""
    validator = require_active_validator(data.validator_id)
    payload_hash = compute_validation_payload_hash(data) if data.idempotency_key is not None else None
    if data.idempotency_key is not None and payload_hash is not None:
        existing = selectors.find_validation_by_idempotency_key(validator.id, data.idempotency_key)
        if existing is not None:
            return resolve_existing_validation(existing, payload_hash)

    stop_id = derive_stop_id(validator)
    decided_at = now or clock.now()
    try:
        return process_validation_transaction(
            data,
            validator=validator,
            stop_id=stop_id,
            decided_at=decided_at,
            payload_hash=payload_hash,
        )
    except IntegrityError:
        if data.idempotency_key is None or payload_hash is None:
            raise
        existing = selectors.find_validation_by_idempotency_key(validator.id, data.idempotency_key)
        if existing is None:
            raise
        return resolve_existing_validation(existing, payload_hash)


@dataclass(frozen=True)
class StaffTicketView:
    """Support view of one ticket for staff (FR-084). Journeys and validity come from the validation evaluator."""

    ticket: Ticket
    journeys: dict[str, int | None]
    validity: dict[str, Any]
    validations: dict[str, int]


def build_staff_ticket_view(ticket: Ticket, *, clock: Clock = default_clock) -> StaffTicketView:
    """Describe a ticket's entitlement exactly as a validation at this moment would see it (FR-084, FR-041)."""
    context = build_validity_context(ticket)
    terms = context.terms or {}
    return StaffTicketView(
        ticket=ticket,
        journeys={
            "permitted": terms.get("journeys"),
            "used": context.accepted_validation_count,
            "remaining": compute_effective_remaining_journeys(context),
        },
        validity={
            "firstUseAt": context.first_accepted_at,
            "periodEndsAt": compute_effective_valid_until(
                period_minutes=terms.get("period_minutes"),
                activated_at=context.activated_at,
                valid_until=context.valid_until,
                first_accepted_at=context.first_accepted_at,
            ),
            "absoluteExpiry": normalize_utc_datetime(terms.get("expires_at")),
            "expiredNow": is_ticket_expired(context, clock.now()),
        },
        validations=selectors.count_validation_results(ticket),
    )
