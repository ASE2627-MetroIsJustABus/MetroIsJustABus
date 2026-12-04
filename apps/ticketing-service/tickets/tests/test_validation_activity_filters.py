"""Tests for FR-082 staff ticket usage and validation activity filtering (MET-67)."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from common.clock import Clock
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets import services
from tickets.models import Ticket, ValidationAttempt, Validator

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-082")]


class _FixedClock(Clock):
    """Deterministic clock for multi-period activity fixture generation."""

    def __init__(self, fixed_now: datetime) -> None:
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        return self._fixed_now


def _create_ticket(
    passenger_id: uuid.UUID,
    ticket_type: TicketType,
    *,
    status: str = Ticket.Status.ISSUED,
) -> Ticket:
    """Create a ticket fixture for multi-type validation activity tests."""
    now = datetime.now(UTC)
    purchase = Purchase.objects.create(
        passenger_id=passenger_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint=f"fr082-{uuid.uuid4().hex[:8]}",
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_fr082",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="fr082-corr",
    )
    return Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_id,
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=purchase.price_cents,
        currency=purchase.currency,
        status=status,
        issued_at=now,
    )


def _seed_activity_fixture(passenger_id: uuid.UUID) -> dict[str, object]:
    """Seed multiple ticket types, stops/validators, and time periods with accepted and rejected attempts."""
    t0 = datetime(2026, 12, 4, 8, 0, 0, tzinfo=UTC)
    stop_a = uuid.uuid4()
    stop_b = uuid.uuid4()
    val_a1 = Validator.objects.create(stop_id=stop_a, status=Validator.Status.ACTIVE, code="VAL-A1")
    val_a2 = Validator.objects.create(stop_id=stop_a, status=Validator.Status.ACTIVE, code="VAL-A2")
    val_b1 = Validator.objects.create(stop_id=stop_b, status=Validator.Status.ACTIVE, code="VAL-B1")

    single_type = TicketType.objects.create(
        code="SINGLE_FR082",
        name="Single",
        description="One journey.",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    ten_type = TicketType.objects.create(
        code="TEN_FR082",
        name="10-Journey",
        description="Ten journeys.",
        price_cents=1200,
        currency="EUR",
        terms={"journeys": 10},
    )

    t_single = _create_ticket(passenger_id, single_type)
    t_ten = _create_ticket(passenger_id, ten_type)
    t_cancelled = _create_ticket(passenger_id, ten_type, status=Ticket.Status.CANCELLED)

    # Period 1 (T0..T0+3h):
    # - a1: t_single ACCEPTED at T0
    # - a2: t_single REJECTED (NO_JOURNEYS_LEFT) at T0+1h
    # - b1: t_ten ACCEPTED at T0+2h
    o1 = services.accept_validation_request(
        services.ValidationInput(ticket_id=t_single.id, validator_id=val_a1.id, used_at=t0),
        clock=_FixedClock(t0),
    )
    o2 = services.accept_validation_request(
        services.ValidationInput(ticket_id=t_single.id, validator_id=val_a2.id, used_at=t0 + timedelta(hours=1)),
        clock=_FixedClock(t0 + timedelta(hours=1)),
    )
    o3 = services.accept_validation_request(
        services.ValidationInput(ticket_id=t_ten.id, validator_id=val_b1.id, used_at=t0 + timedelta(hours=2)),
        clock=_FixedClock(t0 + timedelta(hours=2)),
    )

    # Period 2 (T0+24h..):
    # - a1: t_cancelled REJECTED (CANCELLED) at T0+26h
    # - b1: unknown ticket REJECTED (UNKNOWN_TICKET) at T0+27h
    o4 = services.accept_validation_request(
        services.ValidationInput(ticket_id=t_cancelled.id, validator_id=val_a1.id, used_at=t0 + timedelta(hours=26)),
        clock=_FixedClock(t0 + timedelta(hours=26)),
    )
    o5 = services.accept_validation_request(
        services.ValidationInput(ticket_id=uuid.uuid4(), validator_id=val_b1.id, used_at=t0 + timedelta(hours=27)),
        clock=_FixedClock(t0 + timedelta(hours=27)),
    )

    return {
        "t0": t0,
        "stop_a": stop_a,
        "stop_b": stop_b,
        "val_a1": val_a1,
        "val_a2": val_a2,
        "val_b1": val_b1,
        "single_type": single_type,
        "ten_type": ten_type,
        "outcomes": {"o1": o1, "o2": o2, "o3": o3, "o4": o4, "o5": o5},
    }


def test_individual_filters_by_period_stop_validator_and_ticket_type(passenger_id: uuid.UUID) -> None:
    """Verify each individual filter dimension returns the exact matching activity records (FR-082)."""
    fx = _seed_activity_fixture(passenger_id)
    t0: datetime = fx["t0"]  # type: ignore[assignment]
    outcomes: dict[str, services.ValidationOutcome] = fx["outcomes"]  # type: ignore[assignment]

    # Period 1 only: [T0, T0+3h) -> o1, o2, o3
    p1 = services.query_validation_activity(
        services.ValidationActivityFilter(start=t0, end=t0 + timedelta(hours=3)),
    )
    assert {r.attempt_id for r in p1} == {
        outcomes["o1"].attempt_id,
        outcomes["o2"].attempt_id,
        outcomes["o3"].attempt_id,
    }

    # Stop A -> o1, o2, o4
    by_stop_a = services.query_validation_activity(
        services.ValidationActivityFilter(stop_id=fx["stop_a"]),  # type: ignore[arg-type]
    )
    assert {r.attempt_id for r in by_stop_a} == {
        outcomes["o1"].attempt_id,
        outcomes["o2"].attempt_id,
        outcomes["o4"].attempt_id,
    }

    # Validator val_a1 -> o1, o4
    val_a1: Validator = fx["val_a1"]  # type: ignore[assignment]
    by_val_a1 = services.query_validation_activity(
        services.ValidationActivityFilter(validator_id=val_a1.id),
    )
    assert {r.attempt_id for r in by_val_a1} == {
        outcomes["o1"].attempt_id,
        outcomes["o4"].attempt_id,
    }

    # Ticket type SINGLE_FR082 -> o1, o2
    by_single = services.query_validation_activity(
        services.ValidationActivityFilter(ticket_type_code="SINGLE_FR082"),
    )
    assert {r.attempt_id for r in by_single} == {
        outcomes["o1"].attempt_id,
        outcomes["o2"].attempt_id,
    }


def test_combined_filters_reconcile_successful_and_failed_activity_without_line_data(
    passenger_id: uuid.UUID,
) -> None:
    """Reconcile combined filters across period, stop/validator, and ticket type with no fabricated line/trip stats."""
    fx = _seed_activity_fixture(passenger_id)
    t0: datetime = fx["t0"]  # type: ignore[assignment]
    outcomes: dict[str, services.ValidationOutcome] = fx["outcomes"]  # type: ignore[assignment]
    single_type: TicketType = fx["single_type"]  # type: ignore[assignment]

    # Combined: Period 1 + Stop A + SINGLE_FR082 -> o1 (ACCEPTED) and o2 (REJECTED: NO_JOURNEYS_LEFT).
    combined_filter = services.ValidationActivityFilter(
        start=t0,
        end=t0 + timedelta(hours=3),
        stop_id=fx["stop_a"],  # type: ignore[arg-type]
        ticket_type_id=single_type.id,
    )
    records = services.query_validation_activity(combined_filter)
    assert {r.attempt_id for r in records} == {outcomes["o1"].attempt_id, outcomes["o2"].attempt_id}

    summary = services.summarize_validation_activity(combined_filter)
    assert summary.total_attempts == 2
    assert summary.accepted_count == 1
    assert summary.rejected_count == 1
    assert summary.by_reason == {"NO_JOURNEYS_LEFT": 1}
    assert summary.by_ticket_type_code == {"SINGLE_FR082": 2}
    assert summary.by_stop_id == {str(fx["stop_a"]): 2}

    # Combined with result=REJECTED -> only o2.
    rejected_only = services.query_validation_activity(
        services.ValidationActivityFilter(
            start=t0,
            end=t0 + timedelta(hours=3),
            stop_id=fx["stop_a"],  # type: ignore[arg-type]
            ticket_type_id=single_type.id,
            result=ValidationAttempt.Result.REJECTED,
        ),
    )
    assert [r.attempt_id for r in rejected_only] == [outcomes["o2"].attempt_id]

    # Verify A-13: no line or trip identifiers are fabricated in records or summaries.
    record_fields = {f.name for f in dataclasses.fields(services.ValidationActivityRecord)}
    summary_fields = {f.name for f in dataclasses.fields(services.ValidationActivitySummary)}
    assert "line_id" not in record_fields and "trip_id" not in record_fields
    assert "by_line" not in summary_fields and "by_trip" not in summary_fields
