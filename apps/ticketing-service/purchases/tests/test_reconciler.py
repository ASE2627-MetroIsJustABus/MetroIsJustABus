"""Purchase reconciler (design §6.3, OQ-02): PENDING purchases end in exactly one ticket or a failure, never twice.

Time comes from a fake clock and payments from fake clients; nothing sleeps.
"""

import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.conf import LazySettings
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient

from outbox.models import OutboxEvent
from purchases import services
from purchases.clients import PaymentOutcome, PaymentResult
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-033")]

START = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, now: datetime = START) -> None:
        self.current = now

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class ScriptedPaymentClient:
    """Returns the scripted results in order and records every call."""

    def __init__(self, *results: PaymentResult) -> None:
        self.results = list(results)
        self.calls: list[dict[str, object]] = []

    def pay(
        self, *, idempotency_key: uuid.UUID, amount_cents: int, currency: str, payment_method_token: str
    ) -> PaymentResult:
        self.calls.append(
            {"key": idempotency_key, "amount": amount_cents, "currency": currency, "token": payment_method_token}
        )
        return self.results.pop(0)


class IdempotentSim:
    """Models payment-sim's idempotency by key: the first call charges, later calls replay (N-05)."""

    def __init__(self, *, lose_first_response: bool = False) -> None:
        self.lose_first_response = lose_first_response
        self.charge_count: dict[uuid.UUID, int] = {}
        self.payment_ids: dict[uuid.UUID, str] = {}
        self.calls = 0

    def pay(
        self, *, idempotency_key: uuid.UUID, amount_cents: int, currency: str, payment_method_token: str
    ) -> PaymentResult:
        self.calls += 1
        first = idempotency_key not in self.payment_ids
        if first:
            self.payment_ids[idempotency_key] = f"pay_{uuid.uuid4()}"
            self.charge_count[idempotency_key] = 1
            if self.lose_first_response:
                return PaymentResult(PaymentOutcome.UNCERTAIN)  # approved at the sim, response lost
        return PaymentResult(PaymentOutcome.APPROVED, payment_id=self.payment_ids[idempotency_key])


UNCERTAIN = PaymentResult(PaymentOutcome.UNCERTAIN)


def approved(payment_id: str = "pay_replayed") -> PaymentResult:
    return PaymentResult(PaymentOutcome.APPROVED, payment_id=payment_id)


def _pending_purchase(ticket_type: TicketType, clock: FakeClock, passenger_id: uuid.UUID | None = None) -> Purchase:
    """A purchase whose in-request payment attempt was uncertain (timeout): 202 PENDING (AS-06)."""
    outcome = services.create_purchase(
        services.PurchaseRequest(
            passenger_id=passenger_id or uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=ticket_type.id,
            expected_price_cents=ticket_type.price_cents,
            payment_method_token="sim_slow",
        ),
        payment_client=ScriptedPaymentClient(UNCERTAIN),
        correlation_id="corr-reconciler",
        clock=clock,
    )
    assert outcome.http_status == 202
    return Purchase.objects.get(id=outcome.purchase_id)


def _reconcile(client: object, clock: FakeClock, jitter: Callable[[], float] = lambda: 1.0) -> services.ReconcileResult:
    return services.reconcile_due_purchases(payment_client=client, batch_size=20, clock=clock, jitter=jitter)  # type: ignore[arg-type]  # fake client


# --- outcomes of a reconciliation pass ---


@pytest.mark.django_db
@pytest.mark.req("NFR-015")
def test_as06_timeout_is_completed_by_the_reconciler_with_one_ticket_and_one_event(
    ticket_type: TicketType, api_client_for: Callable[[uuid.UUID, str], APIClient]
) -> None:
    clock = FakeClock()
    passenger_id = uuid.uuid4()
    purchase = _pending_purchase(ticket_type, clock, passenger_id)
    sim = ScriptedPaymentClient(approved("pay_after_timeout"))

    assert _reconcile(sim, clock).claimed == 0  # not due yet: the API path scheduled the first retry
    clock.advance(settings_retry_after())
    result = _reconcile(sim, clock)

    assert (result.claimed, result.completed, result.failed, result.pending) == (1, 1, 0, 0)
    assert sim.calls == [{"key": purchase.id, "amount": 150, "currency": "EUR", "token": "sim_slow"}]
    purchase.refresh_from_db()
    assert (purchase.status, purchase.payment_id) == (Purchase.Status.COMPLETED, "pay_after_timeout")
    assert Ticket.objects.filter(purchase=purchase).count() == 1
    assert OutboxEvent.objects.filter(event_type="TicketPurchased").count() == 1

    # AS-19: the passenger now sees the completed purchase with its ticket.
    body = api_client_for(passenger_id, "passenger").get(f"/api/ticketing/v1/purchases/{purchase.id}").json()
    assert body["status"] == "COMPLETED"
    assert body["ticketId"] == str(Ticket.objects.get(purchase=purchase).id)


@pytest.mark.django_db
@pytest.mark.req("NFR-015", "NFR-022")
def test_as07_approved_but_response_lost_is_replayed_with_the_same_key_and_charged_once(
    ticket_type: TicketType,
) -> None:
    clock = FakeClock()
    sim = IdempotentSim(lose_first_response=True)
    outcome = services.create_purchase(
        services.PurchaseRequest(
            passenger_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=ticket_type.id,
            expected_price_cents=150,
            payment_method_token="sim_lose_response",
        ),
        payment_client=sim,
        correlation_id="corr-lost",
        clock=clock,
    )
    assert outcome.http_status == 202

    clock.advance(settings_retry_after())
    _reconcile(sim, clock)
    _reconcile(sim, clock)  # a later pass finds nothing to do

    purchase = Purchase.objects.get(id=outcome.purchase_id)
    assert purchase.status == Purchase.Status.COMPLETED
    assert purchase.payment_id == sim.payment_ids[purchase.id]
    assert sim.charge_count == {purchase.id: 1}
    assert sim.calls == 2  # the request's attempt and one replay with the same key
    assert Ticket.objects.filter(purchase=purchase).count() == 1
    assert OutboxEvent.objects.count() == 1


@pytest.mark.django_db
def test_declined_on_replay_fails_the_purchase_without_a_ticket(ticket_type: TicketType) -> None:
    clock = FakeClock()
    purchase = _pending_purchase(ticket_type, clock)
    clock.advance(settings_retry_after())

    result = _reconcile(ScriptedPaymentClient(PaymentResult(PaymentOutcome.DECLINED, reason="DECLINED")), clock)

    assert (result.completed, result.failed) == (0, 1)
    purchase.refresh_from_db()
    assert (purchase.status, purchase.failure_code, purchase.response_status) == (
        Purchase.Status.FAILED,
        "PAYMENT_DECLINED",
        422,
    )
    assert not Ticket.objects.exists()
    assert not OutboxEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.req("NFR-015")
def test_still_uncertain_stays_pending_with_capped_backoff_and_is_never_failed(
    ticket_type: TicketType, settings: LazySettings
) -> None:
    settings.PURCHASE_RECONCILE_BACKOFF_BASE_SECONDS = 5
    settings.PURCHASE_RECONCILE_BACKOFF_CAP_SECONDS = 300
    clock = FakeClock()
    purchase = _pending_purchase(ticket_type, clock)  # attempts=1 after the request's own attempt
    sim = ScriptedPaymentClient(*[UNCERTAIN] * 12)
    expected_delays = [10, 20, 40, 80, 160, 300, 300, 300, 300, 300, 300, 300]

    for expected_attempts, delay in enumerate(expected_delays, start=2):
        purchase.refresh_from_db()
        clock.current = purchase.next_attempt_at
        result = _reconcile(sim, clock, jitter=lambda: 1.0)

        assert (result.claimed, result.pending) == (1, 1)
        purchase.refresh_from_db()
        assert purchase.status == Purchase.Status.PENDING
        assert purchase.attempts == expected_attempts
        assert purchase.next_attempt_at == clock.now() + timedelta(seconds=delay)
        assert _reconcile(sim, clock).claimed == 0  # not due again before the backoff elapses

    assert {call["key"] for call in sim.calls} == {purchase.id}
    assert not Ticket.objects.exists()


@pytest.mark.req("NFR-015")
def test_backoff_doubles_from_the_base_applies_jitter_and_never_exceeds_the_cap(settings: LazySettings) -> None:
    settings.PURCHASE_RECONCILE_BACKOFF_BASE_SECONDS = 5
    settings.PURCHASE_RECONCILE_BACKOFF_CAP_SECONDS = 300

    full = [services.reconcile_backoff_seconds(n, jitter=lambda: 1.0) for n in range(1, 9)]
    half = [services.reconcile_backoff_seconds(n, jitter=lambda: 0.0) for n in range(1, 9)]

    assert full == [5, 10, 20, 40, 80, 160, 300, 300]
    assert half == [d / 2 for d in full]
    assert services.reconcile_backoff_seconds(10_000, jitter=lambda: 0.999) < 300


@pytest.mark.django_db
@pytest.mark.req("NFR-015")
def test_as08_claim_without_finalize_is_retried_after_the_lease(
    ticket_type: TicketType, settings: LazySettings
) -> None:
    """A reconciler that crashes after claiming leaves the purchase due again once its lease expires."""
    settings.PURCHASE_LEASE_SECONDS = 30
    clock = FakeClock()
    purchase = _pending_purchase(ticket_type, clock)
    clock.advance(settings_retry_after())

    assert services.claim_due_purchases(limit=10, clock=clock) == [purchase.id]  # then the process "crashes"
    clock.advance(29)
    assert services.claim_due_purchases(limit=10, clock=clock) == []
    clock.advance(1)
    result = _reconcile(ScriptedPaymentClient(approved()), clock)

    assert result.completed == 1
    purchase.refresh_from_db()
    assert (purchase.status, purchase.attempts) == (Purchase.Status.COMPLETED, 3)
    assert Ticket.objects.filter(purchase=purchase).count() == 1


@pytest.mark.django_db
def test_terminal_purchases_are_never_claimed(ticket_type: TicketType) -> None:
    clock = FakeClock()
    purchase = _pending_purchase(ticket_type, clock)
    services.finalize_approved(purchase.id, payment_id="pay_api", clock=clock)
    clock.advance(3600)

    sim = ScriptedPaymentClient()
    assert _reconcile(sim, clock).claimed == 0
    assert sim.calls == []


@pytest.mark.django_db
@pytest.mark.req("FR-081")
def test_as12_type_retired_and_repriced_while_pending_issues_the_original_snapshot(ticket_type: TicketType) -> None:
    clock = FakeClock()
    purchase = _pending_purchase(ticket_type, clock)
    original_terms = dict(ticket_type.terms)
    ticket_type.status = TicketType.Status.RETIRED
    ticket_type.price_cents = 999
    ticket_type.terms = {"journeys": 10}
    ticket_type.save()
    clock.advance(settings_retry_after())
    sim = ScriptedPaymentClient(approved())

    _reconcile(sim, clock)

    ticket = Ticket.objects.get(purchase=purchase)
    assert ticket.terms_snapshot == original_terms
    assert (ticket.price_cents, ticket.currency) == (150, "EUR")
    assert sim.calls[0]["amount"] == 150


@pytest.mark.django_db
def test_reconcile_purchases_command_once(ticket_type: TicketType, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    _pending_purchase(ticket_type, clock)
    monkeypatch.setattr("purchases.management.commands.reconcile_purchases.get_payment_client", lambda: _approver())
    out = StringIO()

    call_command("reconcile_purchases", "--once", "--batch-size", "5", stdout=out)

    # The command uses the real clock, which is far past the fake clock's retry time.
    assert "claimed=1, completed=1, failed=0, pending=0" in out.getvalue()
    assert Ticket.objects.count() == 1


def _approver() -> ScriptedPaymentClient:
    return ScriptedPaymentClient(approved("pay_command"))


def settings_retry_after() -> int:
    from django.conf import settings

    return int(settings.PURCHASE_RETRY_AFTER_SECONDS)


# --- races (PostgreSQL: row locks, SKIP LOCKED and uq_tickets_purchase) ---


def _requires_skip_locked() -> None:
    if not connection.features.has_select_for_update_skip_locked:
        pytest.skip("needs SELECT ... FOR UPDATE SKIP LOCKED (PostgreSQL, as in CI)")


@pytest.mark.django_db(transaction=True)
@pytest.mark.req("NFR-015", "NFR-022")
def test_claim_skips_a_purchase_locked_by_another_reconciler(ticket_type: TicketType) -> None:
    _requires_skip_locked()
    clock = FakeClock()
    locked = _pending_purchase(ticket_type, clock)
    free = _pending_purchase(ticket_type, clock)
    clock.advance(settings_retry_after())
    lock_held, release = threading.Event(), threading.Event()

    def other_reconciler() -> None:
        from django.db import transaction

        try:
            with transaction.atomic():
                Purchase.objects.select_for_update().get(id=locked.id)
                lock_held.set()
                release.wait(timeout=10)
        finally:
            connection.close()

    other = threading.Thread(target=other_reconciler)
    other.start()
    try:
        assert lock_held.wait(timeout=10)
        claimed = services.claim_due_purchases(limit=10, clock=clock)
    finally:
        release.set()
        other.join(timeout=10)

    assert claimed == [free.id]
    locked.refresh_from_db()
    assert locked.attempts == 1  # untouched by this reconciler


@pytest.mark.django_db(transaction=True)
@pytest.mark.req("NFR-015", "NFR-022")
@pytest.mark.parametrize("racer", ["second-reconciler", "api-finalize"])
def test_concurrent_finalization_of_one_purchase_issues_exactly_one_ticket(ticket_type: TicketType, racer: str) -> None:
    """Both sides pass the PENDING check and get an approval; the row lock and uq_tickets_purchase allow one ticket."""
    _requires_skip_locked()
    clock = FakeClock()
    purchase = _pending_purchase(ticket_type, clock)
    both_paid = threading.Barrier(2, timeout=10)

    class BarrierSim:
        def pay(self, **_: object) -> PaymentResult:
            both_paid.wait()
            return approved("pay_race")

    errors: list[BaseException] = []

    def reconciler() -> None:
        try:
            services.reconcile_purchase(purchase.id, payment_client=BarrierSim(), clock=clock)  # type: ignore[arg-type]
        except BaseException as exc:  # noqa: BLE001  # re-raised in the main thread below
            errors.append(exc)
        finally:
            connection.close()

    def api_finalize() -> None:
        try:
            both_paid.wait()
            services.finalize_approved(purchase.id, payment_id="pay_race", clock=clock)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [
        threading.Thread(target=reconciler),
        threading.Thread(target=reconciler if racer == "second-reconciler" else api_finalize),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert errors == []
    purchase.refresh_from_db()
    assert purchase.status == Purchase.Status.COMPLETED
    assert Ticket.objects.filter(purchase=purchase).count() == 1
    assert OutboxEvent.objects.count() == 1
