"""Pure ticket validity evaluation rules (FR-041)."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

RESULT_ACCEPTED = "ACCEPTED"
RESULT_REJECTED = "REJECTED"

REASON_UNKNOWN_TICKET = "UNKNOWN_TICKET"
REASON_CANCELLED = "CANCELLED"
REASON_EXPIRED = "EXPIRED"
REASON_NO_JOURNEYS_LEFT = "NO_JOURNEYS_LEFT"
REASON_INVALID_CONTEXT = "INVALID_CONTEXT"

STATUS_EXPIRED = "EXPIRED"
STATUS_CANCELLED = "CANCELLED"
STATUS_USED_UP = "USED_UP"


@dataclass(frozen=True)
class TicketValidityContext:
    """Normalized ticket, terms, and prior-validation inputs for validity evaluation."""

    exists: bool
    status: str | None = None
    terms: dict[str, Any] | None = None
    remaining_journeys: int | None = None
    activated_at: datetime | None = None
    valid_until: datetime | None = None
    accepted_validation_count: int = 0
    first_accepted_at: datetime | None = None
    stop_id: str | None = None


@dataclass(frozen=True)
class ValidationDecision:
    """Outcome of evaluating whether a ticket is valid for an attempted use."""

    result: str
    reason: str | None


def normalize_utc_datetime(value: str | datetime | None) -> datetime | None:
    """Convert an ISO-8601 string or datetime into a UTC-aware datetime, or return None."""
    if value is None:
        return None
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def compute_effective_valid_until(
    *,
    period_minutes: int | None,
    activated_at: datetime | None,
    valid_until: datetime | None,
    first_accepted_at: datetime | None,
) -> datetime | None:
    """Determine the earliest applicable validity-period end from ticket state and history."""
    candidates: list[datetime] = []
    normalized_valid_until = normalize_utc_datetime(valid_until)
    if normalized_valid_until is not None:
        candidates.append(normalized_valid_until)

    if period_minutes is not None:
        period = timedelta(minutes=period_minutes)
        normalized_activated_at = normalize_utc_datetime(activated_at)
        if normalized_activated_at is not None:
            candidates.append(normalized_activated_at + period)
        normalized_first_accepted = normalize_utc_datetime(first_accepted_at)
        if normalized_first_accepted is not None:
            candidates.append(normalized_first_accepted + period)

    return min(candidates) if candidates else None


def is_ticket_expired(context: TicketValidityContext, at_time: datetime) -> bool:
    """Return True if the ticket is already expired or has reached its expiry boundary at at_time."""
    if context.status == STATUS_EXPIRED:
        return True

    normalized_now = normalize_utc_datetime(at_time)
    assert normalized_now is not None  # at_time is always provided by the caller

    terms = context.terms or {}
    absolute_expiry = normalize_utc_datetime(terms.get("expires_at"))
    if absolute_expiry is not None and normalized_now >= absolute_expiry:
        return True

    effective_valid_until = compute_effective_valid_until(
        period_minutes=terms.get("period_minutes"),
        activated_at=context.activated_at,
        valid_until=context.valid_until,
        first_accepted_at=context.first_accepted_at,
    )
    return effective_valid_until is not None and normalized_now >= effective_valid_until


def compute_effective_remaining_journeys(context: TicketValidityContext) -> int | None:
    """Compute remaining journeys from ticket state and prior accepted validations without double-counting."""
    terms = context.terms or {}
    permitted_journeys = terms.get("journeys")
    candidates: list[int] = []

    if context.remaining_journeys is not None:
        candidates.append(context.remaining_journeys)
    if permitted_journeys is not None:
        candidates.append(permitted_journeys - context.accepted_validation_count)

    return min(candidates) if candidates else None


def has_no_journeys_left(context: TicketValidityContext) -> bool:
    """Return True if the ticket is used up or has zero remaining permitted journeys."""
    if context.status == STATUS_USED_UP:
        return True
    remaining = compute_effective_remaining_journeys(context)
    return remaining is not None and remaining <= 0


def is_invalid_context(context: TicketValidityContext, at_time: datetime) -> bool:
    """Return True if the ticket is not yet valid at at_time or not valid at the current stop (FR-042)."""
    terms = context.terms or {}
    valid_from = normalize_utc_datetime(terms.get("valid_from"))
    normalized_now = normalize_utc_datetime(at_time)
    assert normalized_now is not None  # at_time is always provided by the caller
    if valid_from is not None and normalized_now < valid_from:
        return True

    allowed_stop_ids = terms.get("allowed_stop_ids")
    if allowed_stop_ids is not None and context.stop_id is not None:
        return str(context.stop_id) not in {str(stop) for stop in allowed_stop_ids}
    return False


def evaluate_ticket_validity(context: TicketValidityContext, at_time: datetime) -> ValidationDecision:
    """Decide ticket validity in precedence order: unknown, cancelled, expired, no journeys left, invalid context."""
    if not context.exists:
        return ValidationDecision(result=RESULT_REJECTED, reason=REASON_UNKNOWN_TICKET)
    if context.status == STATUS_CANCELLED:
        return ValidationDecision(result=RESULT_REJECTED, reason=REASON_CANCELLED)
    if is_ticket_expired(context, at_time):
        return ValidationDecision(result=RESULT_REJECTED, reason=REASON_EXPIRED)
    if has_no_journeys_left(context):
        return ValidationDecision(result=RESULT_REJECTED, reason=REASON_NO_JOURNEYS_LEFT)
    if is_invalid_context(context, at_time):
        return ValidationDecision(result=RESULT_REJECTED, reason=REASON_INVALID_CONTEXT)
    return ValidationDecision(result=RESULT_ACCEPTED, reason=None)
