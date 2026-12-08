"""Fixed-clock production purchase/validation flow; no preseeded operational results."""

from datetime import timedelta
from typing import Any  # Any: canonical business observations and management JSON

from metro_common.testdata import AT, FixedClock, id_for

from purchases.clients import get_payment_client
from purchases.services import PurchaseRequest, create_purchase
from ticket_types.models import TicketType
from tickets.models import Ticket
from tickets.services import ValidationInput, accept_validation_request


def inspect_dataset() -> dict[str, Any]:
    return {
        "types": list(
            TicketType.objects.filter(code__startswith="D01-")
            .order_by("code")
            .values("code", "price_cents", "currency", "terms")
        ),
        "issued_tickets": [
            {
                "kind": ticket.ticket_type.code,
                "status": ticket.status,
                "remaining_journeys": ticket.remaining_journeys,
                "terms": ticket.terms_snapshot,
                "issued_at": ticket.issued_at.isoformat(),
                "activated_at": ticket.activated_at.isoformat() if ticket.activated_at else None,
                "valid_until": ticket.valid_until.isoformat() if ticket.valid_until else None,
            }
            for ticket in Ticket.objects.filter(passenger_id=id_for("user:passenger"))
            .select_related("ticket_type")
            .order_by("ticket_type__code")
        ],
    }


def run_action(action: str) -> dict[str, Any]:
    if action != "flow":
        raise ValueError("Only the core fixture line has a defined mutation action")
    outcomes = {}
    traces = []
    for name in ("single", "ten", "hour"):
        kind = TicketType.objects.get(pk=id_for("type:" + name))
        request = PurchaseRequest(
            passenger_id=id_for("user:passenger"),
            idempotency_key=id_for("purchase-key:" + name),
            ticket_type_id=kind.id,
            expected_price_cents=kind.price_cents,
            payment_method_token="sim_approve",
        )
        receipt = create_purchase(
            request, payment_client=get_payment_client(), correlation_id="data01-" + name, clock=FixedClock()
        )
        assert receipt.http_status == 201
        replay = create_purchase(
            request, payment_client=get_payment_client(), correlation_id="data01-" + name, clock=FixedClock()
        )
        assert receipt.body == replay.body
        ticket = Ticket.objects.get(purchase_id=receipt.purchase_id)
        results = []
        # One distinct use for the multi-journey type avoids deciding an open anti-passback window.
        minutes = [5] if name == "ten" else [5, 6] if name == "single" else [5, 64, 65]
        for index, minute in enumerate(minutes):
            instant = AT + timedelta(minutes=minute)
            data = ValidationInput(
                ticket_id=ticket.id,
                validator_id=id_for("validator:CEN"),
                used_at=instant,
                idempotency_key=id_for(f"validation-key:{name}:{index}"),
            )
            result = accept_validation_request(data, clock=FixedClock(instant))
            again = accept_validation_request(data, clock=FixedClock(instant))
            assert result.attempt_id == again.attempt_id
            results.append(result.reason or result.result)
        ticket.refresh_from_db()
        outcomes[name] = results + ([ticket.remaining_journeys] if name != "hour" else [ticket.valid_until.isoformat()])
        traces.append(
            {
                "purchase_id": str(receipt.purchase_id),
                "ticket_id": str(ticket.id),
                "issued_at": ticket.issued_at.isoformat(),
            }
        )
    return {"entitlements": outcomes, "traces": traces}
