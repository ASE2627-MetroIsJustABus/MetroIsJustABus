"""Staff ticket-type create, edit, and retire services with FR-081 snapshot preservation (FR-080, FR-081)."""

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from django.db import IntegrityError, transaction

from ticket_types.exceptions import InvalidTicketTypeData, TicketTypeCodeConflict, TicketTypeNotFound
from ticket_types.models import TicketType
from tickets.terms import snapshot_terms
from tickets.validity import normalize_utc_datetime

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_CODE_MAX_LENGTH = 50
_NAME_MAX_LENGTH = 200

# Keys the validity evaluator (tickets/validity.py) understands; any other key would be silently
# ignored at validation time and could turn a limited ticket into an unlimited one (FR-048, MET-196).
SUPPORTED_TERMS_KEYS = frozenset({"journeys", "period_minutes", "expires_at", "valid_from", "allowed_stop_ids"})


@dataclass(frozen=True)
class TicketTypeCreate:
    """Configuration fields required to create a new TicketType (FR-080)."""

    code: str
    name: str
    description: str
    price_cents: int
    currency: str = "EUR"
    terms: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TicketTypeUpdate:
    """Editable configuration fields for an existing TicketType (FR-080, FR-081)."""

    name: str | None = None
    description: str | None = None
    price_cents: int | None = None
    currency: str | None = None
    terms: dict[str, Any] | None = None


def _validate_required_text(value: Any, *, field_name: str, max_length: int | None = None) -> str:
    """Validate a non-blank string field and enforce an optional maximum length."""
    if not isinstance(value, str):
        raise InvalidTicketTypeData(f"{field_name} must be a string.")
    stripped = value.strip()
    if not stripped:
        raise InvalidTicketTypeData(f"{field_name} must not be blank.")
    if max_length is not None and len(stripped) > max_length:
        raise InvalidTicketTypeData(f"{field_name} must be at most {max_length} characters.")
    return stripped


def _validate_price_cents(price_cents: Any) -> int:
    """Validate that price_cents is a non-negative integer."""
    if isinstance(price_cents, bool) or not isinstance(price_cents, int) or price_cents < 0:
        raise InvalidTicketTypeData("price_cents must be a non-negative integer.")
    return price_cents


def _validate_currency(currency: Any) -> str:
    """Validate that currency is a three-letter uppercase ISO currency code."""
    if not isinstance(currency, str) or not _CURRENCY_RE.fullmatch(currency):
        raise InvalidTicketTypeData("currency must be a 3-letter uppercase ISO code (for example, EUR).")
    return currency


def _validate_positive_int(value: Any, *, field_name: str) -> int:
    """Validate that a numeric term (journeys or period_minutes) is a positive integer."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidTicketTypeData(f"terms.{field_name} must be a positive integer.")
    return value


def _validate_iso_datetime(value: Any, *, field_name: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime or raise InvalidTicketTypeData."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidTicketTypeData(f"terms.{field_name} must be an ISO-8601 datetime string.")
    try:
        parsed = normalize_utc_datetime(value.strip())
    except ValueError as exc:
        raise InvalidTicketTypeData(f"terms.{field_name} must be a valid ISO-8601 datetime string.") from exc
    if parsed is None:
        raise InvalidTicketTypeData(f"terms.{field_name} must be a valid ISO-8601 datetime string.")
    return parsed


def _validate_allowed_stop_ids(value: Any) -> list[str]:
    """Validate allowed_stop_ids as a non-empty list of non-blank stop identifier strings."""
    if not isinstance(value, list) or not value:
        raise InvalidTicketTypeData("terms.allowed_stop_ids must be a non-empty list of stop identifiers.")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidTicketTypeData("Each entry in terms.allowed_stop_ids must be a non-blank string.")
        normalized.append(item.strip())
    return normalized


def validate_ticket_type_terms(terms: Any) -> dict[str, Any]:
    """Validate ticket-type validity and usage-condition terms and return a deep copy (FR-080)."""
    if not isinstance(terms, Mapping):
        raise InvalidTicketTypeData("terms must be a JSON object.")

    unknown_keys = sorted(str(key) for key in terms if key not in SUPPORTED_TERMS_KEYS)
    if unknown_keys:
        raise InvalidTicketTypeData(
            f"terms contains unsupported keys: {', '.join(unknown_keys)}. "
            f"Supported keys: {', '.join(sorted(SUPPORTED_TERMS_KEYS))}."
        )

    copied = snapshot_terms(terms)
    try:
        json.dumps(copied)
    except (TypeError, ValueError) as exc:
        raise InvalidTicketTypeData("terms must be JSON-serializable.") from exc

    if "journeys" in copied and copied["journeys"] is not None:
        copied["journeys"] = _validate_positive_int(copied["journeys"], field_name="journeys")

    if "period_minutes" in copied and copied["period_minutes"] is not None:
        copied["period_minutes"] = _validate_positive_int(copied["period_minutes"], field_name="period_minutes")

    valid_from_dt: datetime | None = None
    if "valid_from" in copied and copied["valid_from"] is not None:
        valid_from_dt = _validate_iso_datetime(copied["valid_from"], field_name="valid_from")

    expires_at_dt: datetime | None = None
    if "expires_at" in copied and copied["expires_at"] is not None:
        expires_at_dt = _validate_iso_datetime(copied["expires_at"], field_name="expires_at")

    if valid_from_dt is not None and expires_at_dt is not None and expires_at_dt <= valid_from_dt:
        raise InvalidTicketTypeData("terms.expires_at must be strictly after terms.valid_from.")

    if "allowed_stop_ids" in copied and copied["allowed_stop_ids"] is not None:
        copied["allowed_stop_ids"] = _validate_allowed_stop_ids(copied["allowed_stop_ids"])

    return copied


def create_ticket_type(data: TicketTypeCreate) -> TicketType:
    """Create and persist a new active TicketType for staff catalogue management (FR-080)."""
    code = _validate_required_text(data.code, field_name="code", max_length=_CODE_MAX_LENGTH)
    name = _validate_required_text(data.name, field_name="name", max_length=_NAME_MAX_LENGTH)
    description = _validate_required_text(data.description, field_name="description")
    price_cents = _validate_price_cents(data.price_cents)
    currency = _validate_currency(data.currency)
    terms = validate_ticket_type_terms(data.terms)

    try:
        with transaction.atomic():
            return TicketType.objects.create(
                code=code,
                name=name,
                description=description,
                price_cents=price_cents,
                currency=currency,
                terms=terms,
                status=TicketType.Status.ACTIVE,
            )
    except IntegrityError as exc:
        raise TicketTypeCodeConflict() from exc


def apply_ticket_type_changes(ticket_type: TicketType, changes: TicketTypeUpdate) -> list[str]:
    """Validate and mutate editable fields on a TicketType instance, returning updated field names."""
    validated: dict[str, Any] = {}
    if changes.name is not None:
        validated["name"] = _validate_required_text(changes.name, field_name="name", max_length=_NAME_MAX_LENGTH)
    if changes.description is not None:
        validated["description"] = _validate_required_text(changes.description, field_name="description")
    if changes.price_cents is not None:
        validated["price_cents"] = _validate_price_cents(changes.price_cents)
    if changes.currency is not None:
        validated["currency"] = _validate_currency(changes.currency)
    if changes.terms is not None:
        validated["terms"] = validate_ticket_type_terms(changes.terms)

    if not validated:
        return []

    for field_name, value in validated.items():
        setattr(ticket_type, field_name, value)
    return [*validated.keys(), "updated_at"]


def update_ticket_type(ticket_type_id: uuid.UUID, changes: TicketTypeUpdate) -> TicketType:
    """Update a TicketType configuration atomically without altering any already-issued tickets (FR-080, FR-081)."""
    with transaction.atomic():
        ticket_type = TicketType.objects.select_for_update().filter(id=ticket_type_id).first()
        if ticket_type is None:
            raise TicketTypeNotFound()
        update_fields = apply_ticket_type_changes(ticket_type, changes)
        if update_fields:
            ticket_type.save(update_fields=update_fields)
        return ticket_type


def retire_ticket_type(ticket_type_id: uuid.UUID) -> TicketType:
    """Retire a TicketType from sale while keeping historical purchases and issued tickets intact (FR-080, FR-103)."""
    with transaction.atomic():
        ticket_type = TicketType.objects.select_for_update().filter(id=ticket_type_id).first()
        if ticket_type is None:
            raise TicketTypeNotFound()
        if ticket_type.status == TicketType.Status.RETIRED:
            return ticket_type
        ticket_type.status = TicketType.Status.RETIRED
        ticket_type.save(update_fields=["status", "updated_at"])
        return ticket_type
