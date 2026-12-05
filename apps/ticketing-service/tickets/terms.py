"""Immutable issued-ticket terms snapshot helpers (FR-081)."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from tickets.models import Ticket


@dataclass(frozen=True)
class IssuedTicketTerms:
    """Immutable commercial and validity terms captured for a purchased ticket (FR-081)."""

    price_cents: int
    currency: str
    terms: dict[str, Any]


def snapshot_terms(terms: Mapping[str, Any]) -> dict[str, Any]:
    """Return a deep copy of ticket-type terms so later edits cannot mutate issued snapshots (FR-081)."""
    return deepcopy(dict(terms))


def extract_issued_terms(ticket: Ticket) -> IssuedTicketTerms:
    """Return the preserved price, currency, and terms snapshot stored on an issued ticket (FR-081)."""
    raw_terms = ticket.terms_snapshot if isinstance(ticket.terms_snapshot, Mapping) else {}
    return IssuedTicketTerms(
        price_cents=ticket.price_cents,
        currency=ticket.currency,
        terms=snapshot_terms(raw_terms),
    )


def has_preserved_terms(ticket: Ticket, expected: IssuedTicketTerms) -> bool:
    """Return True when an issued ticket still retains its original price, currency, and terms (FR-081)."""
    return extract_issued_terms(ticket) == expected
