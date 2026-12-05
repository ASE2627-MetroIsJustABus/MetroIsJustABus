"""Ticket type configuration update service preserving issued-ticket terms (FR-080, FR-081)."""

import uuid
from dataclasses import dataclass
from typing import Any

from django.db import transaction

from ticket_types.models import TicketType
from tickets.terms import snapshot_terms


@dataclass(frozen=True)
class TicketTypeUpdate:
    """Editable configuration fields for an existing TicketType (FR-081)."""

    name: str | None = None
    description: str | None = None
    price_cents: int | None = None
    currency: str | None = None
    terms: dict[str, Any] | None = None


def apply_ticket_type_changes(ticket_type: TicketType, changes: TicketTypeUpdate) -> list[str]:
    """Mutate editable fields on a TicketType instance and return the list of updated field names."""
    update_fields: list[str] = []
    if changes.name is not None:
        ticket_type.name = changes.name
        update_fields.append("name")
    if changes.description is not None:
        ticket_type.description = changes.description
        update_fields.append("description")
    if changes.price_cents is not None:
        ticket_type.price_cents = changes.price_cents
        update_fields.append("price_cents")
    if changes.currency is not None:
        ticket_type.currency = changes.currency
        update_fields.append("currency")
    if changes.terms is not None:
        ticket_type.terms = snapshot_terms(changes.terms)
        update_fields.append("terms")
    if update_fields:
        update_fields.append("updated_at")
    return update_fields


def update_ticket_type(ticket_type_id: uuid.UUID, changes: TicketTypeUpdate) -> TicketType:
    """Update a TicketType configuration atomically without altering any already-issued tickets (FR-081)."""
    with transaction.atomic():
        ticket_type = TicketType.objects.select_for_update().get(id=ticket_type_id)
        update_fields = apply_ticket_type_changes(ticket_type, changes)
        if update_fields:
            ticket_type.save(update_fields=update_fields)
        return ticket_type
