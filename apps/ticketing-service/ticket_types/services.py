"""Staff ticket-type creation, editing, and retirement services (FR-080, FR-081)."""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db import IntegrityError, transaction

from ticket_types.exceptions import InvalidTicketTypeData, TicketTypeCodeConflict, TicketTypeNotFound
from ticket_types.models import TicketType
from tickets.terms import snapshot_terms

CURRENCY_PATTERN = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class TicketTypeCreate:
    """Input data required for staff to create a new TicketType (FR-080)."""

    code: str
    name: str
    description: str
    price_cents: int
    currency: str
    terms: dict[str, Any]


@dataclass(frozen=True)
class TicketTypeUpdate:
    """Editable configuration fields for an existing TicketType (FR-080, FR-081)."""

    name: str | None = None
    description: str | None = None
    price_cents: int | None = None
    currency: str | None = None
    terms: dict[str, Any] | None = None


def validate_ticket_type_code(code: str) -> str:
    """Validate that a ticket-type code is non-empty and within 50 characters (FR-080)."""
    cleaned = code.strip()
    if not cleaned or len(cleaned) > 50:
        raise InvalidTicketTypeData()
    return cleaned


def validate_ticket_type_name(name: str) -> str:
    """Validate that a ticket-type name is non-empty and within 200 characters (FR-080)."""
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 200:
        raise InvalidTicketTypeData()
    return cleaned


def validate_price_cents(price_cents: int) -> int:
    """Validate that ticket-type price_cents is a non-negative integer (FR-080)."""
    if isinstance(price_cents, bool) or not isinstance(price_cents, int) or price_cents < 0:
        raise InvalidTicketTypeData()
    return price_cents


def validate_currency(currency: str) -> str:
    """Validate that currency is a 3-letter uppercase ISO-4217 code (FR-080)."""
    if not CURRENCY_PATTERN.match(currency):
        raise InvalidTicketTypeData()
    return currency


def validate_positive_int_term(terms: dict[str, Any], key: str) -> None:
    """Validate that an optional numeric term such as journeys or period_minutes is a positive int."""
    if key not in terms or terms[key] is None:
        return
    value = terms[key]
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidTicketTypeData()


def validate_allowed_stop_ids_term(terms: dict[str, Any]) -> None:
    """Validate that optional allowed_stop_ids is a list of valid UUID strings."""
    if "allowed_stop_ids" not in terms or terms["allowed_stop_ids"] is None:
        return
    stop_ids = terms["allowed_stop_ids"]
    if not isinstance(stop_ids, list):
        raise InvalidTicketTypeData()
    for raw_id in stop_ids:
        if not isinstance(raw_id, str):
            raise InvalidTicketTypeData()
        try:
            uuid.UUID(raw_id)
        except ValueError as exc:
            raise InvalidTicketTypeData() from exc


def validate_expires_at_term(terms: dict[str, Any]) -> None:
    """Validate that optional expires_at is a parseable ISO-8601 timestamp string."""
    if "expires_at" not in terms or terms["expires_at"] is None:
        return
    raw_expiry = terms["expires_at"]
    if not isinstance(raw_expiry, str):
        raise InvalidTicketTypeData()
    try:
        datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidTicketTypeData() from exc


def validate_terms_config(terms: dict[str, Any]) -> dict[str, Any]:
    """Validate ticket-type validity and condition terms and return a deep copy (FR-080)."""
    if not isinstance(terms, dict):
        raise InvalidTicketTypeData()
    validate_positive_int_term(terms, "journeys")
    validate_positive_int_term(terms, "period_minutes")
    validate_allowed_stop_ids_term(terms)
    validate_expires_at_term(terms)
    return snapshot_terms(terms)


def create_ticket_type(data: TicketTypeCreate) -> TicketType:
    """Validate inputs and create a new ACTIVE TicketType for staff management (FR-080)."""
    code = validate_ticket_type_code(data.code)
    name = validate_ticket_type_name(data.name)
    price_cents = validate_price_cents(data.price_cents)
    currency = validate_currency(data.currency)
    terms = validate_terms_config(data.terms)

    try:
        with transaction.atomic():
            return TicketType.objects.create(
                code=code,
                name=name,
                description=data.description,
                price_cents=price_cents,
                currency=currency,
                terms=terms,
                status=TicketType.Status.ACTIVE,
            )
    except IntegrityError as exc:
        raise TicketTypeCodeConflict() from exc


def apply_ticket_type_changes(ticket_type: TicketType, changes: TicketTypeUpdate) -> list[str]:
    """Validate and apply editable fields on a TicketType instance, returning updated field names."""
    update_fields: list[str] = []
    if changes.name is not None:
        ticket_type.name = validate_ticket_type_name(changes.name)
        update_fields.append("name")
    if changes.description is not None:
        ticket_type.description = changes.description
        update_fields.append("description")
    if changes.price_cents is not None:
        ticket_type.price_cents = validate_price_cents(changes.price_cents)
        update_fields.append("price_cents")
    if changes.currency is not None:
        ticket_type.currency = validate_currency(changes.currency)
        update_fields.append("currency")
    if changes.terms is not None:
        ticket_type.terms = validate_terms_config(changes.terms)
        update_fields.append("terms")
    if update_fields:
        update_fields.append("updated_at")
    return update_fields


def update_ticket_type(ticket_type_id: uuid.UUID, changes: TicketTypeUpdate) -> TicketType:
    """Update a TicketType configuration atomically without altering already-issued tickets (FR-080, FR-081)."""
    with transaction.atomic():
        ticket_type = TicketType.objects.select_for_update().filter(id=ticket_type_id).first()
        if ticket_type is None:
            raise TicketTypeNotFound()
        update_fields = apply_ticket_type_changes(ticket_type, changes)
        if update_fields:
            ticket_type.save(update_fields=update_fields)
        return ticket_type


def retire_ticket_type(ticket_type_id: uuid.UUID) -> TicketType:
    """Retire a TicketType so it leaves the passenger catalogue while preserving issued tickets (FR-080, FR-081)."""
    with transaction.atomic():
        ticket_type = TicketType.objects.select_for_update().filter(id=ticket_type_id).first()
        if ticket_type is None:
            raise TicketTypeNotFound()
        if ticket_type.status != TicketType.Status.RETIRED:
            ticket_type.status = TicketType.Status.RETIRED
            ticket_type.save(update_fields=["status", "updated_at"])
        return ticket_type
