"""Unit tests for the shared event contracts and cross-cutting helpers (NFR-080)."""

import uuid
from datetime import UTC, datetime

import pytest
from metro_common.broker_auth import require_broker_credentials
from metro_common.correlation import get_correlation_id, reset_correlation_id, set_correlation_id
from metro_common.events import (
    CORE_EVENT_NAMESPACE,
    DisruptionCreatedV1,
    EventEnvelope,
    TicketPurchasedV1,
    TicketValidatedV1,
    build_core_event_envelope,
)
from metro_common.testdata import id_for, require_target
from pydantic import ValidationError

pytestmark = pytest.mark.unit

AT = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def _disruption() -> DisruptionCreatedV1:
    return DisruptionCreatedV1(
        disruption_id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
        disruption_type="DELAY",
        action="CREATED",
        status="ACTIVE",
        version=1,
        title="Delay",
        effective_from=AT,
        source="STAFF",
        entity_type="LINE",
        entity_id="L1",
    )


@pytest.mark.req("NFR-013")
def test_core_event_id_is_deterministic_per_event_key() -> None:
    first = build_core_event_envelope(_disruption(), event_key="disruption:1:v1", occurred_at=AT, correlation_id="c")
    again = build_core_event_envelope(_disruption(), event_key="disruption:1:v1", occurred_at=AT, correlation_id="c")
    other = build_core_event_envelope(_disruption(), event_key="disruption:1:v2", occurred_at=AT, correlation_id="c")

    assert first.event_id == again.event_id == uuid.uuid5(CORE_EVENT_NAMESPACE, "disruption:1:v1")
    assert other.event_id != first.event_id


@pytest.mark.req("FR-064")
def test_core_envelope_carries_type_version_producer_and_camel_case_payload() -> None:
    envelope = build_core_event_envelope(_disruption(), event_key="k", occurred_at=AT, correlation_id="corr-1")
    body = envelope.model_dump(mode="json", by_alias=True)

    assert (body["type"], body["version"], body["producer"]) == ("DisruptionCreated", 1, "core-backend")
    assert body["correlationId"] == "corr-1"
    assert body["payload"]["disruptionId"] == "11111111-1111-1111-1111-111111111111"
    assert "disruption_id" not in body["payload"]
    assert DisruptionCreatedV1.ROUTING_KEY == "core.disruption.created"


@pytest.mark.req("NFR-006")
def test_envelope_requires_every_field_and_is_immutable() -> None:
    with pytest.raises(ValidationError):
        EventEnvelope.model_validate({"type": "X", "version": 1, "producer": "p", "payload": {}})
    envelope = build_core_event_envelope(_disruption(), event_key="k", occurred_at=AT, correlation_id="c")
    with pytest.raises(ValidationError):
        envelope.type = "Changed"  # type: ignore[misc]


@pytest.mark.req("NFR-056")
def test_ticket_validated_carries_no_ticket_or_passenger_identifier() -> None:
    fields = set(TicketValidatedV1.model_fields)
    assert fields == {"validation_id", "validator_id", "stop_id", "validated_at"}
    assert not fields & {"ticket_id", "passenger_id", "line_id", "trip_id"}
    assert TicketValidatedV1.ROUTING_KEY == "ticketing.ticket.validated"


@pytest.mark.req("FR-036")
def test_ticket_purchased_parses_its_camel_case_wire_form() -> None:
    ids = {name: str(uuid.uuid4()) for name in ("purchaseId", "ticketId", "passengerId", "ticketTypeId")}
    event = TicketPurchasedV1.model_validate(
        {**ids, "priceCents": 150, "currency": "EUR", "issuedAt": "2026-12-08T09:00:00Z"}
    )
    assert str(event.purchase_id) == ids["purchaseId"]
    assert (event.price_cents, TicketPurchasedV1.TYPE, TicketPurchasedV1.VERSION) == (150, "TicketPurchased", 1)
    with pytest.raises(ValidationError):
        TicketPurchasedV1.model_validate({**ids, "priceCents": "lots", "currency": "EUR", "issuedAt": "x"})


@pytest.mark.req("NFR-070")
def test_correlation_id_is_set_and_restored_per_context() -> None:
    assert get_correlation_id() is None
    outer = set_correlation_id("outer")
    inner = set_correlation_id("inner")
    assert get_correlation_id() == "inner"
    reset_correlation_id(inner)
    assert get_correlation_id() == "outer"
    reset_correlation_id(outer)
    assert get_correlation_id() is None


@pytest.mark.req("NFR-053")
@pytest.mark.parametrize(("user", "password"), [("", "pw-nfr080"), ("guest", "pw-nfr080"), ("svc", "")])
def test_broker_credentials_reject_guest_or_missing_without_echoing_them(user: str, password: str) -> None:
    with pytest.raises(ValueError, match="non-guest") as error:
        require_broker_credentials(user, password)
    assert "pw-nfr080" not in str(error.value)


@pytest.mark.req("NFR-053")
def test_explicit_broker_credentials_are_accepted() -> None:
    require_broker_credentials("ticketing", "s3cret-not-real")


@pytest.mark.req("NFR-085")
def test_fixture_ids_are_deterministic_and_reset_needs_the_exact_disposable_target() -> None:
    assert id_for("line:L1") == id_for("line:L1") != id_for("line:L2")
    require_target("data01-0123456789ab", "data01-0123456789ab")
    for target, configured in (("data01-0123456789ab", "data01-ffffffffffff"), ("production", "production")):
        with pytest.raises(ValueError):
            require_target(target, configured)
