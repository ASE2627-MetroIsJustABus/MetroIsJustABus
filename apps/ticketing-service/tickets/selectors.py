import uuid
from datetime import datetime

from django.db.models import Count, Prefetch, Q, QuerySet

from tickets.models import Ticket, TicketStateChange, ValidationAttempt, Validator


def get_validator(validator_id: uuid.UUID) -> Validator | None:
    """Return a validator by its identifier, or None if it does not exist (FR-040)."""
    return Validator.objects.filter(id=validator_id).first()


def get_ticket_by_id(ticket_id: uuid.UUID) -> Ticket | None:
    """Return a ticket by its identifier, or None if it does not exist (FR-040)."""
    return Ticket.objects.filter(id=ticket_id).first()


def get_ticket_for_validation(ticket_id: uuid.UUID) -> Ticket | None:
    """Return a ticket locked FOR UPDATE within an atomic transaction, or None if missing (FR-046)."""
    return Ticket.objects.select_for_update().filter(id=ticket_id).first()


def count_accepted_validations(ticket: Ticket) -> int:
    """Return the count of prior accepted validation attempts for a ticket (FR-041)."""
    return ticket.validation_attempts.filter(result=ValidationAttempt.Result.ACCEPTED).count()


def get_first_accepted_validation_time(ticket: Ticket) -> datetime | None:
    """Return the earliest decided_at timestamp of prior accepted validations, or None (FR-041)."""
    first_attempt = (
        ticket.validation_attempts.filter(result=ValidationAttempt.Result.ACCEPTED)
        .order_by("decided_at", "created_at")
        .first()
    )
    return first_attempt.decided_at if first_attempt is not None else None


def list_passenger_tickets(passenger_id: uuid.UUID) -> QuerySet[Ticket]:
    """Return all tickets associated with a passenger's account (FR-034)."""
    return (
        Ticket.objects.filter(passenger_id=passenger_id)
        .select_related("ticket_type")
        .prefetch_related("validation_attempts", "state_changes")
        .order_by("-issued_at", "-created_at")
    )


def get_passenger_ticket(ticket_id: uuid.UUID, passenger_id: uuid.UUID) -> Ticket | None:
    """Return a single ticket for a passenger, or None if not found or owned by another (FR-034, FR-102)."""
    return (
        Ticket.objects.filter(id=ticket_id, passenger_id=passenger_id)
        .select_related("ticket_type")
        .prefetch_related("validation_attempts", "state_changes")
        .first()
    )


def get_ticket_validation_history(ticket: Ticket) -> QuerySet[ValidationAttempt]:
    """Return validation attempts for a ticket ordered newest first (FR-034)."""
    return ticket.validation_attempts.all().order_by("-decided_at", "-created_at")


def get_validation_attempt(attempt_id: uuid.UUID) -> ValidationAttempt | None:
    """Return a validation attempt by its identifier, or None if not found (FR-043)."""
    return ValidationAttempt.objects.filter(id=attempt_id).first()


def get_successful_validation(attempt_id: uuid.UUID) -> ValidationAttempt | None:
    """Return an accepted validation attempt by ID, excluding rejected attempts (FR-043)."""
    return ValidationAttempt.objects.filter(id=attempt_id, result=ValidationAttempt.Result.ACCEPTED).first()


def list_successful_validations(ticket: Ticket) -> QuerySet[ValidationAttempt]:
    """Return only accepted validation attempts for a ticket, ordered newest first (FR-043)."""
    return ticket.validation_attempts.filter(result=ValidationAttempt.Result.ACCEPTED).order_by(
        "-decided_at", "-created_at"
    )


def find_validation_by_idempotency_key(validator_id: uuid.UUID, idempotency_key: uuid.UUID) -> ValidationAttempt | None:
    """Return an existing validation attempt for a validator and idempotency key, or None (FR-045)."""
    return ValidationAttempt.objects.filter(validator_id=validator_id, idempotency_key=idempotency_key).first()


def list_failed_validations(
    *,
    reason: str | None = None,
    stop_id: uuid.UUID | None = None,
    validator_id: uuid.UUID | None = None,
    ticket_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> QuerySet[ValidationAttempt]:
    """Return rejected validation attempts filtered by reason, stop, validator, ticket, or period (FR-047)."""
    qs = (
        ValidationAttempt.objects.filter(result=ValidationAttempt.Result.REJECTED)
        .select_related("validator", "ticket")
        .order_by("-decided_at", "-created_at")
    )
    if reason is not None:
        qs = qs.filter(reason=reason)
    if stop_id is not None:
        qs = qs.filter(stop_id=stop_id)
    if validator_id is not None:
        qs = qs.filter(validator_id=validator_id)
    if ticket_id is not None:
        qs = qs.filter(presented_ticket_id=ticket_id)
    if since is not None:
        qs = qs.filter(decided_at__gte=since)
    if until is not None:
        qs = qs.filter(decided_at__lt=until)
    return qs


def _apply_period_filter(
    qs: QuerySet[ValidationAttempt],
    *,
    start: datetime | None,
    end: datetime | None,
) -> QuerySet[ValidationAttempt]:
    """Filter validation attempts to the half-open [start, end) period (FR-082)."""
    if start is not None:
        qs = qs.filter(decided_at__gte=start)
    if end is not None:
        qs = qs.filter(decided_at__lt=end)
    return qs


def _apply_location_filter(
    qs: QuerySet[ValidationAttempt],
    *,
    stop_id: uuid.UUID | None,
    validator_id: uuid.UUID | None,
) -> QuerySet[ValidationAttempt]:
    """Filter validation attempts by derived stop or validator device (FR-082)."""
    if stop_id is not None:
        qs = qs.filter(stop_id=stop_id)
    if validator_id is not None:
        qs = qs.filter(validator_id=validator_id)
    return qs


def _apply_ticket_type_filter(
    qs: QuerySet[ValidationAttempt],
    *,
    ticket_type_id: uuid.UUID | None,
    ticket_type_code: str | None,
) -> QuerySet[ValidationAttempt]:
    """Filter validation attempts by the associated ticket's type ID or code (FR-082)."""
    if ticket_type_id is not None:
        qs = qs.filter(ticket__ticket_type_id=ticket_type_id)
    if ticket_type_code is not None:
        qs = qs.filter(ticket__ticket_type__code=ticket_type_code)
    return qs


def list_validation_activity(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    stop_id: uuid.UUID | None = None,
    validator_id: uuid.UUID | None = None,
    ticket_type_id: uuid.UUID | None = None,
    ticket_type_code: str | None = None,
    result: str | None = None,
) -> QuerySet[ValidationAttempt]:
    """Query ticket usage and validation activity by period, stop/validator, ticket type, and result (FR-082)."""
    qs = ValidationAttempt.objects.select_related("validator", "ticket", "ticket__ticket_type").order_by(
        "-decided_at", "-created_at"
    )
    qs = _apply_period_filter(qs, start=start, end=end)
    qs = _apply_location_filter(qs, stop_id=stop_id, validator_id=validator_id)
    qs = _apply_ticket_type_filter(qs, ticket_type_id=ticket_type_id, ticket_type_code=ticket_type_code)
    if result is not None:
        qs = qs.filter(result=result)
    return qs


def get_ticket_for_staff(ticket_id: uuid.UUID) -> Ticket | None:
    """Return any ticket with its type and ordered state changes for a staff support lookup (FR-084)."""
    return (
        Ticket.objects.filter(id=ticket_id)
        .select_related("ticket_type")
        .prefetch_related(Prefetch("state_changes", queryset=TicketStateChange.objects.order_by("created_at", "id")))
        .first()
    )


def count_validation_results(ticket: Ticket) -> dict[str, int]:
    """Return total, accepted and rejected validation attempt counts for a ticket in one query (FR-084)."""
    return ticket.validation_attempts.aggregate(
        total=Count("id"),
        accepted=Count("id", filter=Q(result=ValidationAttempt.Result.ACCEPTED)),
        rejected=Count("id", filter=Q(result=ValidationAttempt.Result.REJECTED)),
    )


def list_ticket_validation_attempts(ticket_id: uuid.UUID) -> QuerySet[ValidationAttempt]:
    """Return a ticket's validation attempts; ordering comes from the staff pagination (FR-084)."""
    return ValidationAttempt.objects.filter(ticket_id=ticket_id)
