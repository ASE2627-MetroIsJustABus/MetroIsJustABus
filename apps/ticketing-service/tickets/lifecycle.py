"""Explicit ticket lifecycle states, allowed transitions, and transition recording (FR-035)."""

from typing import Any

from django.db import transaction

from tickets.exceptions import InvalidTicketTransition
from tickets.models import Ticket, TicketStateChange

# Explicit lifecycle state machine: maps each current status (or None at issuance)
# to the set of target statuses permitted by FR-035.
ALLOWED_TRANSITIONS: dict[str | None, frozenset[str]] = {
    None: frozenset({Ticket.Status.ISSUED}),
    Ticket.Status.ISSUED: frozenset(
        {
            Ticket.Status.ACTIVE,
            Ticket.Status.USED_UP,
            Ticket.Status.EXPIRED,
            Ticket.Status.CANCELLED,
        }
    ),
    Ticket.Status.ACTIVE: frozenset(
        {
            Ticket.Status.USED_UP,
            Ticket.Status.EXPIRED,
            Ticket.Status.CANCELLED,
        }
    ),
    Ticket.Status.USED_UP: frozenset(),
    Ticket.Status.EXPIRED: frozenset(),
    Ticket.Status.CANCELLED: frozenset(),
}

TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        Ticket.Status.USED_UP,
        Ticket.Status.EXPIRED,
        Ticket.Status.CANCELLED,
    }
)


def get_allowed_next_statuses(current_status: str | None) -> frozenset[str]:
    """Return the set of lifecycle statuses reachable from current_status (FR-035)."""
    return ALLOWED_TRANSITIONS.get(current_status, frozenset())


def is_terminal_status(status: str) -> bool:
    """Return True if status is a terminal lifecycle state with no outgoing transitions (FR-035)."""
    return status in TERMINAL_STATUSES


def is_transition_allowed(from_status: str | None, to_status: str) -> bool:
    """Return True when transitioning from from_status to to_status is permitted (FR-035)."""
    return to_status in get_allowed_next_statuses(from_status)


def validate_transition(from_status: str | None, to_status: str) -> None:
    """Raise InvalidTicketTransition if transitioning from from_status to to_status is disallowed (FR-035)."""
    if not is_transition_allowed(from_status, to_status):
        raise InvalidTicketTransition(
            detail={
                "fromStatus": from_status,
                "toStatus": to_status,
            }
        )


def record_state_change(
    *,
    ticket: Ticket,
    from_status: str | None,
    to_status: str,
    reason: str,
    correlation_id: str,
) -> TicketStateChange:
    """Validate the transition and persist an append-only TicketStateChange record (FR-035)."""
    validate_transition(from_status, to_status)
    return TicketStateChange.objects.create(
        ticket=ticket,
        from_status=from_status,
        to_status=to_status,
        reason=reason,
        correlation_id=correlation_id,
    )


def apply_ticket_updates(
    ticket: Ticket,
    *,
    to_status: str,
    extra_update_fields: dict[str, Any] | None = None,
) -> None:
    """Persist the new ticket status, bumped version, and any extra fields on the ticket row (FR-035)."""
    update_fields = ["status", "version", "updated_at"]
    ticket.status = to_status
    ticket.version += 1
    if extra_update_fields:
        for field_name, value in extra_update_fields.items():
            setattr(ticket, field_name, value)
            if field_name not in update_fields:
                update_fields.append(field_name)
    ticket.save(update_fields=update_fields)


def transition_ticket_status(
    ticket: Ticket,
    *,
    to_status: str,
    reason: str,
    correlation_id: str,
    extra_update_fields: dict[str, Any] | None = None,
) -> TicketStateChange:
    """Atomically validate, apply, and record a ticket lifecycle transition without corrupting state (FR-035)."""
    with transaction.atomic():
        locked_ticket = Ticket.objects.select_for_update().get(id=ticket.id)
        from_status = locked_ticket.status
        validate_transition(from_status, to_status)
        apply_ticket_updates(
            locked_ticket,
            to_status=to_status,
            extra_update_fields=extra_update_fields,
        )
        change = TicketStateChange.objects.create(
            ticket=locked_ticket,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            correlation_id=correlation_id,
        )
        # Keep the caller's in-memory ticket synchronized only after the transition succeeds.
        ticket.status = locked_ticket.status
        ticket.version = locked_ticket.version
        ticket.updated_at = locked_ticket.updated_at
        if extra_update_fields:
            for field_name, value in extra_update_fields.items():
                setattr(ticket, field_name, value)
        return change


def record_ticket_issuance(ticket: Ticket, *, correlation_id: str) -> TicketStateChange:
    """Record the initial None -> ISSUED lifecycle transition for a newly purchased ticket (FR-035)."""
    return record_state_change(
        ticket=ticket,
        from_status=None,
        to_status=Ticket.Status.ISSUED,
        reason=TicketStateChange.Reason.PURCHASE,
        correlation_id=correlation_id,
    )


def expire_ticket(ticket: Ticket, *, correlation_id: str) -> TicketStateChange:
    """Transition an ISSUED or ACTIVE ticket to EXPIRED and record the state change (FR-035)."""
    return transition_ticket_status(
        ticket,
        to_status=Ticket.Status.EXPIRED,
        reason=TicketStateChange.Reason.EXPIRY,
        correlation_id=correlation_id,
    )


def cancel_ticket(ticket: Ticket, *, correlation_id: str) -> TicketStateChange:
    """Transition an ISSUED or ACTIVE ticket to CANCELLED and record the state change (FR-035)."""
    return transition_ticket_status(
        ticket,
        to_status=Ticket.Status.CANCELLED,
        reason=TicketStateChange.Reason.CANCELLATION,
        correlation_id=correlation_id,
    )
