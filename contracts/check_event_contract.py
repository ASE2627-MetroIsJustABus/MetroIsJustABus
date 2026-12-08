"""Validate real producer messages (TicketPurchased and TicketValidated) with an isolated schema-only receiver probe."""

import json
import subprocess
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from generate_openapi import ROOT, configure_schema_generation

CONTRACTS = Path(__file__).resolve().parent


def main() -> None:
    configure_schema_generation("ticketing")
    from purchases.models import Purchase
    from purchases.services import _ticket_purchased_envelope
    from tickets.models import Ticket, ValidationAttempt
    from tickets.services import _ticket_validated_envelope

    receiver_python = (
        ROOT / "packages/metro_common/.venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    )
    if not receiver_python.is_file():
        raise SystemExit("Prepare metro_common and its contracts dependency group first.")

    # Any: the transmitted event is heterogeneous JSON validated in the other process.
    def receive(message: dict[str, Any], event_slug: str = "ticket-purchased") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(receiver_python), str(CONTRACTS / "validate_events.py"), "--stdin", "--event", event_slug],
            input=json.dumps(message),
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )

    seed = json.loads((CONTRACTS / "examples/ticket-purchased.v1.json").read_text(encoding="utf-8"))
    payload = seed["payload"]
    purchase = Purchase(
        id=UUID(payload["purchaseId"]),
        passenger_id=UUID(payload["passengerId"]),
        ticket_type_id=UUID(payload["ticketTypeId"]),
        price_cents=payload["priceCents"],
        currency=payload["currency"],
        correlation_id=seed["correlationId"],
    )
    ticket = Ticket(id=UUID(payload["ticketId"]))
    envelope = _ticket_purchased_envelope(purchase, ticket, issued_at=datetime.fromisoformat(payload["issuedAt"]))
    emitted = envelope.model_dump(mode="json", by_alias=True)
    assert emitted["payload"] == payload

    accepted = receive(emitted, "ticket-purchased")
    assert accepted.returncode == 0, accepted.stderr or accepted.stdout
    receipt = json.loads(accepted.stdout)
    assert receipt == {"valid": True, "eventId": emitted["eventId"], "type": "TicketPurchased", "version": 1}
    print("PASS: TicketPurchased producer message accepted by isolated schema-only receiver probe")

    additive = deepcopy(emitted)
    additive["payload"]["futureField"] = True
    assert receive(additive, "ticket-purchased").returncode == 0

    unsupported = deepcopy(emitted)
    unsupported["version"] = 2
    rejected = receive(unsupported, "ticket-purchased")
    assert rejected.returncode == 2
    assert json.loads(rejected.stdout)["valid"] is False

    # Now verify TicketValidated producer builder against isolated receiver probe.
    val_seed = json.loads((CONTRACTS / "examples/ticket-validated.v1.json").read_text(encoding="utf-8"))
    val_payload = val_seed["payload"]
    attempt = ValidationAttempt(id=UUID(val_payload["validationId"]))
    val_envelope = _ticket_validated_envelope(
        attempt,
        validator_id=UUID(val_payload["validatorId"]),
        stop_id=UUID(val_payload["stopId"]),
        decided_at=datetime.fromisoformat(val_payload["validatedAt"]),
        correlation_id=val_seed["correlationId"],
    )
    val_emitted = val_envelope.model_dump(mode="json", by_alias=True)
    assert val_emitted["payload"] == val_payload
    assert "ticketId" not in val_emitted["payload"]
    assert "passengerId" not in val_emitted["payload"]

    val_accepted = receive(val_emitted, "ticket-validated")
    assert val_accepted.returncode == 0, val_accepted.stderr or val_accepted.stdout
    val_receipt = json.loads(val_accepted.stdout)
    assert val_receipt == {
        "valid": True,
        "eventId": val_emitted["eventId"],
        "type": "TicketValidated",
        "version": 1,
    }
    print("PASS: TicketValidated anonymized producer message accepted by isolated schema-only receiver probe")


if __name__ == "__main__":
    main()
