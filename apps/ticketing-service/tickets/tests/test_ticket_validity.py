from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tickets.validity import (
    TicketValidityContext,
    compute_effective_remaining_journeys,
    compute_effective_valid_until,
    evaluate_ticket_validity,
    normalize_utc_datetime,
)

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-041")]

T0 = datetime(2026, 11, 20, 8, 0, 0, tzinfo=UTC)

DECISION_TABLE: list[tuple[str, TicketValidityContext, datetime, str, str | None]] = [
    (
        "DT-01_unknown_ticket",
        TicketValidityContext(exists=False),
        T0,
        "REJECTED",
        "UNKNOWN_TICKET",
    ),
    (
        "DT-02_10_journey_issued_0_used",
        TicketValidityContext(exists=True, status="ISSUED", terms={"journeys": 10}, remaining_journeys=10),
        T0,
        "ACCEPTED",
        None,
    ),
    (
        "DT-03_10_journey_active_9_used_via_state",
        TicketValidityContext(
            exists=True,
            status="ACTIVE",
            terms={"journeys": 10},
            remaining_journeys=1,
            accepted_validation_count=9,
        ),
        T0,
        "ACCEPTED",
        None,
    ),
    (
        "DT-04_10_journey_used_up_status",
        TicketValidityContext(
            exists=True,
            status="USED_UP",
            terms={"journeys": 10},
            remaining_journeys=0,
            accepted_validation_count=10,
        ),
        T0,
        "REJECTED",
        "NO_JOURNEYS_LEFT",
    ),
    (
        "DT-05_1_journey_exhausted_by_history",
        TicketValidityContext(
            exists=True,
            status="ACTIVE",
            terms={"journeys": 1},
            remaining_journeys=1,
            accepted_validation_count=1,
        ),
        T0,
        "REJECTED",
        "NO_JOURNEYS_LEFT",
    ),
    (
        "DT-06_24h_pass_issued_first_use",
        TicketValidityContext(exists=True, status="ISSUED", terms={"period_minutes": 1440}),
        T0,
        "ACCEPTED",
        None,
    ),
    (
        "DT-07_24h_pass_active_before_boundary",
        TicketValidityContext(
            exists=True,
            status="ACTIVE",
            terms={"period_minutes": 1440},
            activated_at=T0,
            valid_until=T0 + timedelta(hours=24),
            accepted_validation_count=1,
            first_accepted_at=T0,
        ),
        T0 + timedelta(hours=23, minutes=59, seconds=59),
        "ACCEPTED",
        None,
    ),
    (
        "DT-08_24h_pass_exact_expiry_boundary",
        TicketValidityContext(
            exists=True,
            status="ACTIVE",
            terms={"period_minutes": 1440},
            activated_at=T0,
            valid_until=T0 + timedelta(hours=24),
            accepted_validation_count=1,
            first_accepted_at=T0,
        ),
        T0 + timedelta(hours=24),
        "REJECTED",
        "EXPIRED",
    ),
    (
        "DT-09_24h_pass_expired_via_first_accepted_history",
        TicketValidityContext(
            exists=True,
            status="ACTIVE",
            terms={"period_minutes": 1440},
            accepted_validation_count=1,
            first_accepted_at=T0,
        ),
        T0 + timedelta(hours=24, seconds=1),
        "REJECTED",
        "EXPIRED",
    ),
    (
        "DT-10_absolute_expiry_before_boundary",
        TicketValidityContext(
            exists=True,
            status="ISSUED",
            terms={"journeys": 10, "expires_at": "2026-11-21T08:00:00Z"},
            remaining_journeys=10,
        ),
        T0 + timedelta(hours=23, minutes=59),
        "ACCEPTED",
        None,
    ),
    (
        "DT-11_absolute_expiry_at_boundary",
        TicketValidityContext(
            exists=True,
            status="ISSUED",
            terms={"journeys": 10, "expires_at": "2026-11-21T08:00:00Z"},
            remaining_journeys=10,
        ),
        T0 + timedelta(hours=24),
        "REJECTED",
        "EXPIRED",
    ),
    (
        "DT-12_explicit_expired_status",
        TicketValidityContext(exists=True, status="EXPIRED", terms={"journeys": 10}, remaining_journeys=5),
        T0,
        "REJECTED",
        "EXPIRED",
    ),
    (
        "DT-13_cancelled_ticket",
        TicketValidityContext(exists=True, status="CANCELLED", terms={"journeys": 10}, remaining_journeys=10),
        T0,
        "REJECTED",
        "CANCELLED",
    ),
    (
        "DT-14_cancelled_takes_precedence_over_expired_and_used_up",
        TicketValidityContext(
            exists=True,
            status="CANCELLED",
            terms={"journeys": 1, "expires_at": "2026-11-19T00:00:00Z"},
            remaining_journeys=0,
            accepted_validation_count=1,
        ),
        T0,
        "REJECTED",
        "CANCELLED",
    ),
    (
        "DT-15_expired_takes_precedence_over_no_journeys_left",
        TicketValidityContext(
            exists=True,
            status="ACTIVE",
            terms={"journeys": 1, "expires_at": "2026-11-20T08:00:00Z"},
            remaining_journeys=0,
            accepted_validation_count=1,
        ),
        T0,
        "REJECTED",
        "EXPIRED",
    ),
]


@pytest.mark.parametrize(
    ("case_id", "context", "at_time", "expected_result", "expected_reason"),
    DECISION_TABLE,
    ids=[row[0] for row in DECISION_TABLE],
)
def test_decision_table_evaluate_ticket_validity(
    case_id: str,
    context: TicketValidityContext,
    at_time: datetime,
    expected_result: str,
    expected_reason: str | None,
) -> None:
    """Verify every decision table row produces the documented accept/reject outcome."""
    decision = evaluate_ticket_validity(context, at_time)
    assert decision.result == expected_result, case_id
    assert decision.reason == expected_reason, case_id


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (None, None),
        ("2026-11-20T08:00:00Z", T0),
        ("2026-11-20T10:00:00+02:00", T0),
        (datetime(2026, 11, 20, 8, 0, 0), T0),
    ],
)
def test_normalize_utc_datetime(raw_value: Any, expected: datetime | None) -> None:
    """Ensure ISO strings, naive datetimes, and offset datetimes normalize to UTC."""
    assert normalize_utc_datetime(raw_value) == expected


def test_compute_effective_valid_until_picks_earliest_bound() -> None:
    """Ensure the earliest of valid_until, activated_at+period, and history+period is used."""
    earliest = compute_effective_valid_until(
        period_minutes=60,
        activated_at=T0 + timedelta(minutes=10),
        valid_until=T0 + timedelta(minutes=90),
        first_accepted_at=T0,
    )
    assert earliest == T0 + timedelta(minutes=60)


def test_compute_effective_remaining_journeys_avoids_double_counting() -> None:
    """Ensure remaining_journeys and terms-minus-history do not double-count."""
    context = TicketValidityContext(
        exists=True,
        status="ACTIVE",
        terms={"journeys": 10},
        remaining_journeys=9,
        accepted_validation_count=1,
    )
    assert compute_effective_remaining_journeys(context) == 9


@pytest.mark.req("FR-042")
@pytest.mark.parametrize(
    ("context", "at_time", "expected_result", "expected_reason"),
    [
        (
            TicketValidityContext(
                exists=True,
                status="ISSUED",
                terms={"journeys": 1, "valid_from": (T0 + timedelta(hours=1)).isoformat()},
                remaining_journeys=1,
            ),
            T0,
            "REJECTED",
            "INVALID_CONTEXT",
        ),
        (
            TicketValidityContext(
                exists=True,
                status="ISSUED",
                terms={"journeys": 1, "allowed_stop_ids": ["stop-a"]},
                remaining_journeys=1,
                stop_id="stop-b",
            ),
            T0,
            "REJECTED",
            "INVALID_CONTEXT",
        ),
        (
            TicketValidityContext(
                exists=True,
                status="ISSUED",
                terms={"journeys": 1, "allowed_stop_ids": ["stop-a"]},
                remaining_journeys=1,
                stop_id="stop-a",
            ),
            T0,
            "ACCEPTED",
            None,
        ),
    ],
)
def test_invalid_context_rules(
    context: TicketValidityContext,
    at_time: datetime,
    expected_result: str,
    expected_reason: str | None,
) -> None:
    """Verify valid_from and allowed_stop_ids enforce INVALID_CONTEXT rejections (FR-042)."""
    decision = evaluate_ticket_validity(context, at_time)
    assert decision.result == expected_result
    assert decision.reason == expected_reason
