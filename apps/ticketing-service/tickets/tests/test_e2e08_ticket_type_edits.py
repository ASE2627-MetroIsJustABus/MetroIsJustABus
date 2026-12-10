"""E2E-08 staff ticket-type edits after issuance keep the agreed terms of issued tickets (MET-185).

Through the real ticketing API: staff create a ticket type, a passenger buys it, staff change its price and terms,
the passenger buys again on the new terms, then staff retire it. The first ticket keeps its terms for the passenger
and in the staff lookup, the staff audit names the actor of every edit, and the retired type and its tickets remain
readable (FR-103, A-09). Core network edits and disruption history are covered in core-backend
(``common/tests/test_e2e08_staff_edits_history.py``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from rest_framework.test import APIClient

from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from tickets.models import Ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

API = "/api/ticketing/v1"
STAFF_TYPES = f"{API}/staff/ticket-types"
OLD_TERMS = {"journeys": 5, "period_minutes": 120}
NEW_TERMS = {"journeys": 2, "period_minutes": 60}


def _ok(response: Any, status: int = 200) -> dict[str, Any]:
    assert response.status_code == status, (response.status_code, response.content[:400])
    return dict(response.json())


def _rejected(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, (response.status_code, response.content[:400])
    assert response.json()["error"]["code"] == code


def _approve_payments(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Stand in for payment-sim with an approving client, as the FR-081 purchase tests do."""
    payment = Mock(spec=PaymentClient)
    payment.pay.side_effect = lambda **_: PaymentResult(PaymentOutcome.APPROVED, payment_id=f"pay_{uuid.uuid4()}")
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: payment)
    return payment


def _buy(passenger: APIClient, type_id: str, price_cents: int) -> Any:
    return passenger.post(
        f"{API}/purchases",
        {"ticketTypeId": type_id, "expectedPriceCents": price_cents, "paymentMethodToken": "sim_approve"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_X_CORRELATION_ID="e2e08-purchase",
    )


def _assert_ticket_terms(passenger: APIClient, staff: APIClient, ticket_id: str, price: int, terms: dict) -> None:
    """The passenger view and the staff lookup both show the terms agreed at purchase."""
    mine = _ok(passenger.get(f"{API}/tickets/{ticket_id}"))
    assert (mine["priceCents"], mine["currency"], mine["terms"]) == (price, "EUR", terms)
    assert mine["remainingJourneys"] == terms["journeys"]
    looked_up = _ok(staff.get(f"{API}/staff/tickets/{ticket_id}"))
    assert looked_up["terms"] == terms
    assert looked_up["journeys"]["permitted"] == terms["journeys"]


@pytest.mark.req("E2E-08", "FR-080", "FR-081", "FR-075", "FR-084", "FR-103", "NFR-057")
def test_e2e_08_ticket_type_edit_after_issuance_keeps_old_terms_and_applies_new_ones(
    monkeypatch: pytest.MonkeyPatch,
    api_client_for: Callable[[uuid.UUID, str], APIClient],
) -> None:
    """Edit and retire a ticket type that passengers already hold; old and new tickets keep their own terms."""
    payment = _approve_payments(monkeypatch)
    staff_id = uuid.uuid4()
    staff, passenger = api_client_for(staff_id, "staff"), api_client_for(uuid.uuid4(), "passenger")

    created = _ok(
        staff.post(
            STAFF_TYPES,
            {"code": f"E2E08-{uuid.uuid4().hex[:6]}", "name": "E2E08 Flex", "description": "Five journeys in 2 h.",
             "priceCents": 750, "currency": "EUR", "terms": OLD_TERMS},
            format="json",
        ),
        201,
    )  # fmt: skip
    type_id = str(created["id"])
    old_ticket = str(_ok(_buy(passenger, type_id, 750), 201)["ticketId"])

    # Staff change price and terms after issuance (FR-080).
    edit = {"name": "E2E08 Flex (revised)", "priceCents": 900, "terms": NEW_TERMS}
    _ok(staff.patch(f"{STAFF_TYPES}/{type_id}", edit, format="json"))
    _assert_ticket_terms(passenger, staff, old_ticket, 750, OLD_TERMS)

    # The passenger agrees to the new terms: the old price is refused, the new one issues a ticket on them.
    charges = payment.pay.call_count
    _rejected(_buy(passenger, type_id, 750), 422, "PRICE_CHANGED")
    assert payment.pay.call_count == charges
    offered = {t["id"]: t for t in _ok(passenger.get(f"{API}/ticket-types"))["results"]}
    assert (offered[type_id]["name"], offered[type_id]["priceCents"]) == ("E2E08 Flex (revised)", 900)
    new_ticket = str(_ok(_buy(passenger, type_id, 900), 201)["ticketId"])
    _assert_ticket_terms(passenger, staff, new_ticket, 900, NEW_TERMS)
    _assert_ticket_terms(passenger, staff, old_ticket, 750, OLD_TERMS)

    # Retirement stops new sales but keeps the type and every issued ticket readable (FR-080, FR-103).
    _ok(staff.post(f"{STAFF_TYPES}/{type_id}/retire", format="json"))
    assert type_id not in {t["id"] for t in _ok(passenger.get(f"{API}/ticket-types"))["results"]}
    _rejected(_buy(passenger, type_id, 900), 422, "TICKET_TYPE_NOT_AVAILABLE")
    retired = _ok(staff.get(f"{STAFF_TYPES}/{type_id}"))
    assert (retired["status"], retired["priceCents"], retired["terms"]) == ("RETIRED", 900, NEW_TERMS)
    owned = {t["id"]: t for t in _ok(passenger.get(f"{API}/tickets"))["results"]}
    assert set(owned) == {old_ticket, new_ticket}
    _assert_ticket_terms(passenger, staff, old_ticket, 750, OLD_TERMS)
    assert Ticket.objects.filter(ticket_type_id=type_id).count() == 2

    # The staff audit names the actor and time of every ticket-type edit (NFR-057).
    rows = _ok(staff.get(f"{API}/staff/audit", {"entityType": "ticket_type", "entityId": type_id}))["results"]
    assert sorted(r["action"] for r in rows) == ["ticket_type.created", "ticket_type.retired", "ticket_type.updated"]
    for row in rows:
        assert (row["actorId"], row["actorRole"]) == (str(staff_id), "staff")
        assert row["occurredAt"]
