"""Generate TicketPurchased v1, TicketValidated v1 and PassengerAccountDeleted v1 wire contracts and AsyncAPI 3.0 description (NFR-006).

Run from the repository root using the metro_common environment. This module
only describes the contracts; it does not publish events or modify runtime models.
"""

import argparse
import json
from pathlib import Path

from metro_common.events import EventEnvelope, PassengerAccountDeletedV1, TicketPurchasedV1, TicketValidatedV1
from pydantic import create_model

CONTRACTS = Path(__file__).resolve().parent
TARGET = CONTRACTS / "events" / "ticket-purchased.v1.schema.json"
VALIDATED_TARGET = CONTRACTS / "events" / "ticket-validated.v1.schema.json"
ACCOUNT_DELETED_TARGET = CONTRACTS / "events" / "passenger-account-deleted.v1.schema.json"
ASYNCAPI_TARGET = CONTRACTS / "events" / "ticketing.asyncapi.v1.json"


def render_schema() -> str:
    event_model = create_model(
        "TicketPurchasedEventV1",
        __base__=EventEnvelope,
        payload=(TicketPurchasedV1, ...),
    )
    schema = event_model.model_json_schema(by_alias=True, mode="serialization")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["description"] = (
        "TicketPurchased v1 activity event. Deduplicate by eventId; "
        "this is not an entity-state snapshot. Additional fields are tolerated."
    )
    schema["properties"]["type"]["const"] = TicketPurchasedV1.TYPE
    schema["properties"]["version"]["const"] = TicketPurchasedV1.VERSION
    schema["properties"]["producer"]["const"] = "ticketing-service"
    schema["x-routing-key"] = TicketPurchasedV1.ROUTING_KEY
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def render_ticket_validated_schema() -> str:
    """Render JSON Schema for anonymized TicketValidated v1 events (FR-051, A-03, D-08)."""
    event_model = create_model(
        "TicketValidatedEventV1",
        __base__=EventEnvelope,
        payload=(TicketValidatedV1, ...),
    )
    schema = event_model.model_json_schema(by_alias=True, mode="serialization")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["description"] = (
        "TicketValidated v1 activity event. Deduplicate by eventId; "
        "carries no ticketId or passengerId (D-08, NFR-056). Additional fields are tolerated."
    )
    schema["properties"]["type"]["const"] = TicketValidatedV1.TYPE
    schema["properties"]["version"]["const"] = TicketValidatedV1.VERSION
    schema["properties"]["producer"]["const"] = "ticketing-service"
    schema["x-routing-key"] = TicketValidatedV1.ROUTING_KEY
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def render_account_deleted_schema() -> str:
    """Render JSON Schema for PassengerAccountDeleted v1 (FR-023, NFR-056, A-09): no PII in the payload."""
    event_model = create_model(
        "PassengerAccountDeletedEventV1",
        __base__=EventEnvelope,
        payload=(PassengerAccountDeletedV1, ...),
    )
    schema = event_model.model_json_schema(by_alias=True, mode="serialization")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["description"] = (
        "PassengerAccountDeleted v1 lifecycle event. Deduplicate by eventId; one per deleted account. "
        "Carries only passengerId and deletedAt, no name or contact data (NFR-056, A-09). "
        "Additional fields are tolerated."
    )
    schema["properties"]["type"]["const"] = PassengerAccountDeletedV1.TYPE
    schema["properties"]["version"]["const"] = PassengerAccountDeletedV1.VERSION
    schema["properties"]["producer"]["const"] = "core-backend"
    schema["x-routing-key"] = PassengerAccountDeletedV1.ROUTING_KEY
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def render_asyncapi() -> str:
    """Describe ticketing publisher channels (TicketPurchased and TicketValidated) on metro.events."""
    purchased_example = json.loads((CONTRACTS / "examples/ticket-purchased.v1.json").read_text(encoding="utf-8"))
    validated_example = json.loads((CONTRACTS / "examples/ticket-validated.v1.json").read_text(encoding="utf-8"))
    amqp_binding = {
        "amqp": {
            "is": "routingKey",
            "exchange": {"name": "metro.events", "type": "topic", "durable": True, "autoDelete": False},
            "bindingVersion": "0.3.0",
        }
    }
    document = {
        "asyncapi": "3.0.0",
        "info": {
            "title": "MetroIsJustABus ticketing events",
            "version": "1.0.0",
            "description": (
                "TicketPurchased and TicketValidated v1 contracts emitted by ticketing-service via its "
                "transactional outbox onto the durable topic exchange metro.events. "
                "No broker address or credentials are specified."
            ),
        },
        "defaultContentType": "application/json",
        "channels": {
            "ticketPurchased": {
                "address": TicketPurchasedV1.ROUTING_KEY,
                "messages": {"TicketPurchasedV1": {"$ref": "#/components/messages/TicketPurchasedV1"}},
                "bindings": amqp_binding,
            },
            "ticketValidated": {
                "address": TicketValidatedV1.ROUTING_KEY,
                "messages": {"TicketValidatedV1": {"$ref": "#/components/messages/TicketValidatedV1"}},
                "bindings": amqp_binding,
            },
        },
        "operations": {
            "publishTicketPurchased": {
                "action": "send",
                "channel": {"$ref": "#/channels/ticketPurchased"},
                "messages": [{"$ref": "#/channels/ticketPurchased/messages/TicketPurchasedV1"}],
                "summary": "Publish committed purchase activity through the ticketing outbox relay",
            },
            "publishTicketValidated": {
                "action": "send",
                "channel": {"$ref": "#/channels/ticketValidated"},
                "messages": [{"$ref": "#/channels/ticketValidated/messages/TicketValidatedV1"}],
                "summary": "Publish anonymized accepted entrance validation activity through the ticketing outbox relay",
            },
        },
        "components": {
            "messages": {
                "TicketPurchasedV1": {
                    "name": TicketPurchasedV1.TYPE,
                    "contentType": "application/json",
                    "description": (
                        "Envelope and payload form one JSON message. Deduplicate activity by eventId; "
                        "do not apply entity-state snapshot ordering. Delivery is at least once."
                    ),
                    "correlationId": {"location": "$message.payload#/correlationId"},
                    "payload": {
                        "schemaFormat": "application/schema+json;version=draft-2020-12",
                        "schema": {"$ref": "./ticket-purchased.v1.schema.json"},
                    },
                    "examples": [{"name": "SyntheticPurchase", "payload": purchased_example}],
                },
                "TicketValidatedV1": {
                    "name": TicketValidatedV1.TYPE,
                    "contentType": "application/json",
                    "description": (
                        "Anonymized accepted entrance validation activity event (carries no ticketId or passengerId). "
                        "Deduplicate by eventId; delivery is at least once."
                    ),
                    "correlationId": {"location": "$message.payload#/correlationId"},
                    "payload": {
                        "schemaFormat": "application/schema+json;version=draft-2020-12",
                        "schema": {"$ref": "./ticket-validated.v1.schema.json"},
                    },
                    "examples": [{"name": "SyntheticValidation", "payload": validated_example}],
                },
            }
        },
        "x-requirement": "NFR-006",
        "x-status": "Versioned v1 ticketing event contracts",
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asyncapi", action="store_true", help="generate/check the publisher AsyncAPI description")
    parser.add_argument(
        "--event",
        choices=("ticket-purchased", "ticket-validated", "passenger-account-deleted"),
        default="ticket-purchased",
        help="event schema to generate/check",
    )
    parser.add_argument("--check", action="store_true", help="fail if the committed schema differs; do not write")
    args = parser.parse_args()
    if args.asyncapi:
        target = ASYNCAPI_TARGET
        expected = render_asyncapi()
    elif args.event == "passenger-account-deleted":
        target = ACCOUNT_DELETED_TARGET
        expected = render_account_deleted_schema()
    elif args.event == "ticket-validated":
        target = VALIDATED_TARGET
        expected = render_ticket_validated_schema()
    else:
        target = TARGET
        expected = render_schema()
    if args.check:
        if not target.is_file() or target.read_text(encoding="utf-8") != expected:
            raise SystemExit(f"Contract missing or stale: {target.relative_to(CONTRACTS)}")
        if args.asyncapi:
            print("Ticketing AsyncAPI matches the event metadata and synthetic examples.")
        else:
            print(f"{args.event} v1 schema matches the source models.")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(expected, encoding="utf-8")
    print(f"Generated {target.relative_to(CONTRACTS)}")


if __name__ == "__main__":
    main()
