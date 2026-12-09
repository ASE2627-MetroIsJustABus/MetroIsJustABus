"""Tests for FR-083 staff aggregated ticket-sales indicators per ticket type (MET-68)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from rest_framework.test import APIClient

from common.clock import Clock
from purchases import services as purchase_services
from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from ticket_types import services as ticket_type_services
from ticket_types.models import TicketType

STAFF_SALES_URL = "/api/ticketing/v1/staff/usage/sales"
INTERNAL_MARKERS = ("Traceback", 'File "', "django.", "psycopg", "sqlite", "IntegrityError", "SELECT ")

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-083")]


class _FixedClock(Clock):
    """Deterministic clock for multi-period purchase and ticket-issuance fixtures."""

    def __init__(self, fixed_now: datetime) -> None:
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        return self._fixed_now


class _StubPaymentClient:
    """Stub PaymentClient returning a caller-selected simulated payment outcome."""

    def __init__(self, outcome: PaymentOutcome) -> None:
        self._outcome = outcome

    def pay(
        self,
        *,
        idempotency_key: uuid.UUID,
        amount_cents: int,
        currency: str,
        payment_method_token: str,
    ) -> PaymentResult:
        del idempotency_key, amount_cents, currency, payment_method_token
        if self._outcome is PaymentOutcome.APPROVED:
            return PaymentResult(PaymentOutcome.APPROVED, payment_id=f"pay_{uuid.uuid4().hex[:12]}")
        if self._outcome is PaymentOutcome.DECLINED:
            return PaymentResult(PaymentOutcome.DECLINED)
        return PaymentResult(PaymentOutcome.UNCERTAIN)


def _submit_purchase(
    ticket_type: TicketType,
    *,
    at: datetime,
    outcome: PaymentOutcome = PaymentOutcome.APPROVED,
) -> purchase_services.PurchaseOutcome:
    """Execute a real purchase transition at a controlled timestamp."""
    payment_client: Any = _StubPaymentClient(outcome)
    client_typed: PaymentClient = payment_client
    return purchase_services.create_purchase(
        purchase_services.PurchaseRequest(
            passenger_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=ticket_type.id,
            expected_price_cents=ticket_type.price_cents,
            payment_method_token="sim_token",
        ),
        payment_client=client_typed,
        correlation_id=f"fr083-{uuid.uuid4().hex[:8]}",
        clock=_FixedClock(at),
    )


def _seed_sales_dataset() -> dict[str, Any]:
    """Seed active, repriced, multi-currency, retired, zero-sale, failed, and pending purchases."""
    t0 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=UTC)

    single = ticket_type_services.create_ticket_type(
        ticket_type_services.TicketTypeCreate(
            code="SINGLE_FR083",
            name="Single Journey",
            description="One journey across the network.",
            price_cents=150,
            currency="EUR",
            terms={"journeys": 1},
        )
    )
    day_legacy = ticket_type_services.create_ticket_type(
        ticket_type_services.TicketTypeCreate(
            code="DAY_LEGACY_FR083",
            name="Legacy Day Pass",
            description="24-hour unlimited travel.",
            price_cents=1000,
            currency="EUR",
            terms={"period_minutes": 1440},
        )
    )
    monthly_zero = ticket_type_services.create_ticket_type(
        ticket_type_services.TicketTypeCreate(
            code="MONTHLY_ZERO_FR083",
            name="Monthly Pass",
            description="30-day pass with zero sales.",
            price_cents=3000,
            currency="EUR",
            terms={"period_minutes": 43200},
        )
    )
    tourist_fx = ticket_type_services.create_ticket_type(
        ticket_type_services.TicketTypeCreate(
            code="TOURIST_FX_FR083",
            name="Tourist Pass",
            description="Pass repriced across currencies.",
            price_cents=500,
            currency="EUR",
            terms={"journeys": 5},
        )
    )

    # Day 1 (T0..T0+4h):
    # - 2 approved SINGLE sales at 150 EUR cents each
    # - 1 declined (FAILED) SINGLE purchase -> must not count
    # - 1 uncertain (PENDING) SINGLE purchase -> must not count
    # - 1 approved DAY_LEGACY sale at 1000 EUR cents, then type retired
    # - 1 approved TOURIST_FX sale at 500 EUR cents
    assert _submit_purchase(single, at=t0).http_status == 201
    assert _submit_purchase(single, at=t0 + timedelta(hours=1)).http_status == 201
    assert _submit_purchase(single, at=t0 + timedelta(hours=2), outcome=PaymentOutcome.DECLINED).http_status == 422
    assert _submit_purchase(single, at=t0 + timedelta(hours=3), outcome=PaymentOutcome.UNCERTAIN).http_status == 202
    assert _submit_purchase(day_legacy, at=t0 + timedelta(hours=2)).http_status == 201
    assert _submit_purchase(tourist_fx, at=t0 + timedelta(hours=4)).http_status == 201

    day_legacy = ticket_type_services.retire_ticket_type(day_legacy.id)

    # Day 2 (T0+24h..T0+25h):
    # - Staff raises SINGLE price to 200 EUR cents; 1 new approved sale at 200 EUR cents
    # - Staff switches TOURIST_FX to 600 USD cents; 1 new approved sale at 600 USD cents
    single = ticket_type_services.update_ticket_type(
        single.id,
        ticket_type_services.TicketTypeUpdate(price_cents=200),
    )
    tourist_fx = ticket_type_services.update_ticket_type(
        tourist_fx.id,
        ticket_type_services.TicketTypeUpdate(price_cents=600, currency="USD"),
    )
    assert _submit_purchase(single, at=t0 + timedelta(hours=24)).http_status == 201
    assert _submit_purchase(tourist_fx, at=t0 + timedelta(hours=25)).http_status == 201

    return {
        "t0": t0,
        "single": single,
        "day_legacy": day_legacy,
        "monthly_zero": monthly_zero,
        "tourist_fx": tourist_fx,
    }


@pytest.mark.req("FR-083")
@pytest.mark.req("FR-081")
@pytest.mark.req("FR-101")
@pytest.mark.req("FR-103")
def test_staff_sales_aggregates_reconcile_completed_sales_preserved_prices_retired_and_zero_sale_types(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
) -> None:
    """Reconcile all-time ticket sales per type & currency while preserving frozen issued prices and retired types."""
    seeded = _seed_sales_dataset()
    staff = api_client_for(uuid.uuid4(), "staff")

    resp = staff.get(STAFF_SALES_URL)
    assert resp.status_code == 200
    body = resp.json()

    assert body["grouping"] == ["ticketTypeId", "currency"]
    assert body["period"] == {"basis": "ALL_TIME", "from": None, "to": None}
    assert body["totals"] == {
        "totalTicketsSold": 6,
        "revenueByCurrency": [
            {"currency": "EUR", "ticketsSold": 5, "grossRevenueCents": 2000},
            {"currency": "USD", "ticketsSold": 1, "grossRevenueCents": 600},
        ],
    }

    items = body["items"]
    assert len(items) == 5
    assert sum(row["ticketsSold"] for row in items) == body["totals"]["totalTicketsSold"]
    for ccy_summary in body["totals"]["revenueByCurrency"]:
        ccy = ccy_summary["currency"]
        assert sum(r["ticketsSold"] for r in items if r["currency"] == ccy) == ccy_summary["ticketsSold"]
        assert sum(r["grossRevenueCents"] for r in items if r["currency"] == ccy) == ccy_summary["grossRevenueCents"]

    by_code_ccy = {(r["ticketTypeCode"], r["currency"]): r for r in items}

    # SINGLE: 2 * 150 + 1 * 200 == 500 EUR cents (frozen historical snapshot, not 3 * 200 == 600); FAILED/PENDING omitted.
    assert by_code_ccy[("SINGLE_FR083", "EUR")] == {
        "ticketTypeId": str(seeded["single"].id),
        "ticketTypeCode": "SINGLE_FR083",
        "ticketTypeName": "Single Journey",
        "ticketTypeStatus": "ACTIVE",
        "currentPriceCents": 200,
        "currency": "EUR",
        "ticketsSold": 3,
        "grossRevenueCents": 500,
    }
    # DAY_LEGACY: retired type remains visible with its historical sale intact (FR-103).
    assert by_code_ccy[("DAY_LEGACY_FR083", "EUR")] == {
        "ticketTypeId": str(seeded["day_legacy"].id),
        "ticketTypeCode": "DAY_LEGACY_FR083",
        "ticketTypeName": "Legacy Day Pass",
        "ticketTypeStatus": "RETIRED",
        "currentPriceCents": 1000,
        "currency": "EUR",
        "ticketsSold": 1,
        "grossRevenueCents": 1000,
    }
    # MONTHLY_ZERO: 0-sale active type appears explicitly with 0 tickets and 0 revenue.
    assert by_code_ccy[("MONTHLY_ZERO_FR083", "EUR")] == {
        "ticketTypeId": str(seeded["monthly_zero"].id),
        "ticketTypeCode": "MONTHLY_ZERO_FR083",
        "ticketTypeName": "Monthly Pass",
        "ticketTypeStatus": "ACTIVE",
        "currentPriceCents": 3000,
        "currency": "EUR",
        "ticketsSold": 0,
        "grossRevenueCents": 0,
    }
    # TOURIST_FX: historical EUR sale and post-edit USD sale are separated cleanly by currency.
    assert by_code_ccy[("TOURIST_FX_FR083", "EUR")]["ticketsSold"] == 1
    assert by_code_ccy[("TOURIST_FX_FR083", "EUR")]["grossRevenueCents"] == 500
    assert by_code_ccy[("TOURIST_FX_FR083", "EUR")]["currentPriceCents"] is None
    assert by_code_ccy[("TOURIST_FX_FR083", "USD")]["ticketsSold"] == 1
    assert by_code_ccy[("TOURIST_FX_FR083", "USD")]["grossRevenueCents"] == 600
    assert by_code_ccy[("TOURIST_FX_FR083", "USD")]["currentPriceCents"] == 600


@pytest.mark.req("FR-083")
def test_staff_sales_aggregates_filter_by_period_ticket_type_and_status(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
) -> None:
    """Filter ticket-sales indicators by inclusive [from, to] window, ticketTypeId, and ticketTypeStatus."""
    seeded = _seed_sales_dataset()
    t0: datetime = seeded["t0"]
    staff = api_client_for(uuid.uuid4(), "staff")

    # 1. Day-1 window [T0, T0+4h] excludes Day-2 sales (200 EUR SINGLE and 600 USD TOURIST_FX).
    day1_resp = staff.get(
        STAFF_SALES_URL,
        {
            "from": "2026-12-01T09:00:00Z",
            "to": (t0 + timedelta(hours=4)).isoformat().replace("+00:00", "Z"),
        },
    )
    assert day1_resp.status_code == 200
    day1 = day1_resp.json()
    assert day1["period"] == {
        "basis": "PERIOD",
        "from": "2026-12-01T09:00:00Z",
        "to": "2026-12-01T13:00:00Z",
    }
    assert day1["totals"] == {
        "totalTicketsSold": 4,
        "revenueByCurrency": [{"currency": "EUR", "ticketsSold": 4, "grossRevenueCents": 1800}],
    }
    day1_by_code = {(r["ticketTypeCode"], r["currency"]): r for r in day1["items"]}
    assert day1_by_code[("SINGLE_FR083", "EUR")]["ticketsSold"] == 2
    assert day1_by_code[("SINGLE_FR083", "EUR")]["grossRevenueCents"] == 300
    assert ("TOURIST_FX_FR083", "USD") not in day1_by_code

    # 2. Filter by ticketTypeStatus=RETIRED returns only retired types.
    retired_only = staff.get(STAFF_SALES_URL, {"ticketTypeStatus": "RETIRED"}).json()
    assert [r["ticketTypeCode"] for r in retired_only["items"]] == ["DAY_LEGACY_FR083"]
    assert retired_only["totals"] == {
        "totalTicketsSold": 1,
        "revenueByCurrency": [{"currency": "EUR", "ticketsSold": 1, "grossRevenueCents": 1000}],
    }

    # 3. Filter by ticketTypeId isolates one type; unknown ticketTypeId returns empty items & zero totals.
    single_only = staff.get(STAFF_SALES_URL, {"ticketTypeId": str(seeded["single"].id)}).json()
    assert len(single_only["items"]) == 1
    assert single_only["items"][0]["ticketTypeCode"] == "SINGLE_FR083"
    assert single_only["totals"]["totalTicketsSold"] == 3

    unknown_type = staff.get(STAFF_SALES_URL, {"ticketTypeId": str(uuid.uuid4())}).json()
    assert unknown_type["items"] == []
    assert unknown_type["totals"] == {"totalTicketsSold": 0, "revenueByCurrency": []}


@pytest.mark.req("FR-083")
@pytest.mark.req("FR-101")
@pytest.mark.req("NFR-055")
def test_staff_sales_aggregates_enforce_staff_rbac_and_reject_invalid_queries(
    api_client_for: Callable[[uuid.UUID, str], APIClient],
) -> None:
    """Reject anonymous, passenger, and validator callers, and return standard 400 errors on bad query inputs."""
    unauth = APIClient().get(STAFF_SALES_URL)
    assert unauth.status_code == 401
    assert unauth.json()["error"]["code"] == "NOT_AUTHENTICATED"

    for role in ("passenger", "validator"):
        forbidden = api_client_for(uuid.uuid4(), role).get(STAFF_SALES_URL)
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "PERMISSION_DENIED"

    staff = api_client_for(uuid.uuid4(), "staff")
    bad_params_cases = [
        {"from": "2026-12-05T00:00:00Z", "to": "2026-12-01T00:00:00Z"},
        {"ticketTypeId": "not-a-uuid"},
        {"ticketTypeStatus": "ARCHIVED"},
        {"from": "not-a-datetime"},
        {"from": "1899-01-01T00:00:00Z"},
        {"to": "9999-12-31T23:59:59Z"},
    ]
    for params in bad_params_cases:
        resp = staff.get(STAFF_SALES_URL, params)
        assert resp.status_code == 400, params
        payload = resp.json()
        assert set(payload) == {"error"}
        assert set(payload["error"]) == {"code", "message", "correlationId"}
        assert payload["error"]["code"] == "VALIDATION_ERROR"
        raw_text = resp.content.decode("utf-8")
        for marker in INTERNAL_MARKERS:
            assert marker not in raw_text
