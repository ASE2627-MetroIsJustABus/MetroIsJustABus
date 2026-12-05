import uuid

from django.db.models import QuerySet

from ticket_types.models import TicketType


def active_ticket_types() -> QuerySet[TicketType]:
    """Return all active ticket types available for passenger purchase (FR-031, FR-080)."""
    return TicketType.objects.filter(status=TicketType.Status.ACTIVE)


def list_all_ticket_types(*, status: str | None = None) -> QuerySet[TicketType]:
    """Return ticket types for staff management, optionally filtered by status (FR-080)."""
    qs = TicketType.objects.all().order_by("code")
    if status is not None:
        qs = qs.filter(status=status)
    return qs


def find_ticket_type(ticket_type_id: uuid.UUID) -> TicketType | None:
    """Return a ticket type by ID, or None if not found."""
    return TicketType.objects.filter(id=ticket_type_id).first()
