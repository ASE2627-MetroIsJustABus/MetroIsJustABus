"""Validate TicketPurchased v1, TicketValidated v1 and PassengerAccountDeleted v1 examples and rejection cases (NFR-006)."""

import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

CONTRACTS = Path(__file__).resolve().parent


def _validate_ticket_purchased() -> int:
    schema = json.loads((CONTRACTS / "events/ticket-purchased.v1.schema.json").read_text(encoding="utf-8"))
    # Any: examples are arbitrary JSON; JSON Schema validates their structure.
    example: dict[str, Any] = json.loads((CONTRACTS / "examples/ticket-purchased.v1.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    validator.validate(example)
    print("PASS: complete synthetic TicketPurchased v1 example")

    additive = deepcopy(example)
    additive["futureMetadata"] = "synthetic additive field"
    additive["payload"]["futureField"] = True
    validator.validate(additive)
    print("PASS: unknown additive envelope and payload fields remain accepted (TicketPurchased)")

    invalid = deepcopy(example)
    del invalid["payload"]["ticketId"]
    cases = [("missing required payload.ticketId", invalid)]
    for field, value in (("version", 2), ("type", "TicketValidated"), ("producer", "another-service")):
        invalid = deepcopy(example)
        invalid[field] = value
        cases.append((f"unsupported {field}", invalid))
    for path, value in (
        (("payload", "priceCents"), "250"),
        (("payload", "passengerId"), "not-a-uuid"),
        (("occurredAt",), "not-a-timestamp"),
    ):
        invalid = deepcopy(example)
        target = invalid
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value
        cases.append((f"invalid {'.'.join(path)}", invalid))

    for label, invalid in cases:
        errors = list(validator.iter_errors(invalid))
        if not errors:
            raise SystemExit(f"FAIL: TicketPurchased schema unexpectedly accepted {label}")
        print(f"PASS: rejected {label}")
    return 2 + len(cases)


def _validate_ticket_validated() -> int:
    schema = json.loads((CONTRACTS / "events/ticket-validated.v1.schema.json").read_text(encoding="utf-8"))
    # Any: examples are arbitrary JSON; JSON Schema validates their structure.
    example: dict[str, Any] = json.loads((CONTRACTS / "examples/ticket-validated.v1.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    validator.validate(example)
    assert "ticketId" not in example["payload"] and "passengerId" not in example["payload"]
    print("PASS: complete synthetic anonymized TicketValidated v1 example")

    additive = deepcopy(example)
    additive["futureMetadata"] = "synthetic additive field"
    additive["payload"]["futureField"] = True
    validator.validate(additive)
    print("PASS: unknown additive envelope and payload fields remain accepted (TicketValidated)")

    missing_stop = deepcopy(example)
    del missing_stop["payload"]["stopId"]
    cases = [("missing required payload.stopId", missing_stop)]
    for field, value in (("version", 2), ("type", "TicketPurchased"), ("producer", "another-service")):
        invalid = deepcopy(example)
        invalid[field] = value
        cases.append((f"unsupported {field}", invalid))
    for path, value in (
        (("payload", "stopId"), "not-a-uuid"),
        (("payload", "validatedAt"), "not-a-timestamp"),
        (("occurredAt",), "not-a-timestamp"),
    ):
        invalid = deepcopy(example)
        target = invalid
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value
        cases.append((f"invalid {'.'.join(path)}", invalid))

    for label, invalid in cases:
        errors = list(validator.iter_errors(invalid))
        if not errors:
            raise SystemExit(f"FAIL: TicketValidated schema unexpectedly accepted {label}")
        print(f"PASS: rejected {label}")
    return 2 + len(cases)


def _validate_account_deleted() -> int:
    """PassengerAccountDeleted v1 (FR-023, NFR-056): only passengerId and deletedAt, no contact data."""
    schema = json.loads((CONTRACTS / "events/passenger-account-deleted.v1.schema.json").read_text(encoding="utf-8"))
    # Any: examples are arbitrary JSON; JSON Schema validates their structure.
    example: dict[str, Any] = json.loads(
        (CONTRACTS / "examples/passenger-account-deleted.v1.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    validator.validate(example)
    assert set(example["payload"]) == {"passengerId", "deletedAt"}
    assert set(schema["$defs"]["PassengerAccountDeletedV1"]["properties"]) == {"passengerId", "deletedAt"}
    print("PASS: complete synthetic PassengerAccountDeleted v1 example without personal data")

    additive = deepcopy(example)
    additive["futureMetadata"] = "synthetic additive field"
    additive["payload"]["futureField"] = True
    validator.validate(additive)
    print("PASS: unknown additive envelope and payload fields remain accepted (PassengerAccountDeleted)")

    missing = deepcopy(example)
    del missing["payload"]["passengerId"]
    cases = [("missing required payload.passengerId", missing)]
    for field, value in (("version", 2), ("type", "TicketPurchased"), ("producer", "ticketing-service")):
        invalid = deepcopy(example)
        invalid[field] = value
        cases.append((f"unsupported {field}", invalid))
    for key, value in (("passengerId", "not-a-uuid"), ("deletedAt", "not-a-timestamp")):
        invalid = deepcopy(example)
        invalid["payload"][key] = value
        cases.append((f"invalid payload.{key}", invalid))

    for label, invalid in cases:
        if not list(validator.iter_errors(invalid)):
            raise SystemExit(f"FAIL: PassengerAccountDeleted schema unexpectedly accepted {label}")
        print(f"PASS: rejected {label}")
    return 2 + len(cases)


def main() -> None:
    total = _validate_ticket_purchased() + _validate_ticket_validated() + _validate_account_deleted()
    print(
        f"Passed {total} event contract cases across TicketPurchased v1, TicketValidated v1 "
        "and PassengerAccountDeleted v1."
    )


def validate_stdin(event_slug: str = "ticket-purchased") -> None:
    """Schema-only receiver probe; imports no producer, occupancy, or notification code."""
    schema_file = (
        "events/ticket-validated.v1.schema.json"
        if event_slug == "ticket-validated"
        else "events/ticket-purchased.v1.schema.json"
    )
    schema = json.loads((CONTRACTS / schema_file).read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    message = json.load(sys.stdin)
    errors = list(validator.iter_errors(message))
    if errors:
        print(json.dumps({"valid": False, "violatedKeywords": sorted({error.validator for error in errors})}))
        raise SystemExit(2)
    print(
        json.dumps(
            {"valid": True, "eventId": message["eventId"], "type": message["type"], "version": message["version"]}
        )
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--stdin"]:
        validate_stdin("ticket-purchased")
    elif len(sys.argv) == 4 and sys.argv[1] == "--stdin" and sys.argv[2] == "--event":
        validate_stdin(sys.argv[3])
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit("Usage: validate_events.py [--stdin [--event ticket-purchased|ticket-validated]]")
