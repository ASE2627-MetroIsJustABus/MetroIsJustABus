"""AS-06 against a real payment-sim: the request times out, the reconciler replays the same key, one charge.

Marked `integration` like the other ticketing PostgreSQL tests. The CI job `test-ticketing` runs no payment-sim,
so the test skips itself (reason shown with `pytest -rs`) when nothing accepts connections at PAYMENT_SIM_URL.
`sim_lose_response` (AS-07) is not implemented by payment-sim yet, so AS-07 is covered with a fake client only.
"""

import socket
import uuid
from urllib.parse import urlsplit

import httpx
import pytest
from django.conf import settings

from common.clock import default_clock
from common.http import ServiceHttpClient
from purchases import services
from purchases.clients import PAYMENTS_PATH, HttpPaymentClient
from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.integration, pytest.mark.django_db, pytest.mark.req("FR-033", "NFR-015")]


def _payment_sim_reachable() -> bool:
    url = urlsplit(settings.PAYMENT_SIM_URL)
    try:
        with socket.create_connection((url.hostname or "localhost", url.port or 80), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture
def payment_sim() -> HttpPaymentClient:
    if not _payment_sim_reachable():
        pytest.skip(f"payment-sim not reachable at {settings.PAYMENT_SIM_URL}")
    return HttpPaymentClient(ServiceHttpClient(settings.PAYMENT_SIM_URL, settings.PAYMENT_SIM_TOKEN))


def _charge_count(key: uuid.UUID) -> int:
    response = httpx.get(
        f"{settings.PAYMENT_SIM_URL}{PAYMENTS_PATH}/{key}",
        headers={"Authorization": f"Bearer {settings.PAYMENT_SIM_TOKEN}"},
        timeout=5,
    )
    response.raise_for_status()
    return int(response.json()["chargeCount"])


def test_as06_slow_payment_is_completed_by_the_reconciler_with_one_real_charge(
    payment_sim: HttpPaymentClient, ticket_type: TicketType
) -> None:
    outcome = services.create_purchase(
        services.PurchaseRequest(
            passenger_id=uuid.uuid4(),
            idempotency_key=uuid.uuid4(),
            ticket_type_id=ticket_type.id,
            expected_price_cents=150,
            payment_method_token="sim_slow",  # payment-sim answers after its read-timeout-exceeding delay
        ),
        payment_client=payment_sim,
        correlation_id="corr-real-sim",
    )
    assert outcome.http_status == 202
    purchase = Purchase.objects.get(id=outcome.purchase_id)
    assert purchase.status == Purchase.Status.PENDING

    # Make the purchase due now instead of waiting for the retry delay.
    Purchase.objects.filter(id=purchase.id).update(next_attempt_at=default_clock.now())
    result = services.reconcile_due_purchases(payment_client=payment_sim, batch_size=5)

    assert (result.claimed, result.completed) == (1, 1)
    purchase.refresh_from_db()
    assert purchase.status == Purchase.Status.COMPLETED
    assert Ticket.objects.filter(purchase=purchase).count() == 1
    assert _charge_count(purchase.id) == 1
