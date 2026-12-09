"""NFR-013 retry-safety cell for purchases that had no test: distinct concurrent requests (MET-92)."""

import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from django.db import connection, connections
from rest_framework.test import APIClient

from outbox.models import OutboxEvent
from purchases.clients import PaymentOutcome, PaymentResult
from purchases.models import Purchase
from purchases.tests.test_purchase_api import buy
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-033", "NFR-013")]


@pytest.mark.django_db(transaction=True)
def test_concurrent_purchases_with_distinct_keys_each_issue_exactly_one_ticket(
    api_client_for: Callable[[uuid.UUID, str], APIClient], ticket_type: TicketType, payment: Mock
) -> None:
    """Distinct keys are distinct purchases: none is merged into another and none is issued twice."""
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent purchase test requires PostgreSQL row locking")
    payment.pay.side_effect = lambda *args, **kwargs: PaymentResult(
        PaymentOutcome.APPROVED, payment_id=str(uuid.uuid4())
    )
    passenger_id = uuid.uuid4()
    keys = [str(uuid.uuid4()) for _ in range(5)]
    start = Barrier(len(keys))

    def submit(key: str) -> tuple[int, str]:
        try:
            client = api_client_for(passenger_id, "passenger")
            start.wait(timeout=15)
            response = buy(client, ticket_type, key)
            return response.status_code, response.json()["id"]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(keys)) as executor:
        results = list(executor.map(submit, keys))

    assert {status for status, _ in results} == {201}
    assert len({purchase_id for _, purchase_id in results}) == len(keys)
    purchases = Purchase.objects.filter(passenger_id=passenger_id)
    assert {str(key) for key in purchases.values_list("idempotency_key", flat=True)} == set(keys)
    assert set(purchases.values_list("status", flat=True)) == {Purchase.Status.COMPLETED}
    assert payment.pay.call_count == len(keys)
    # Payment key = purchase id (N-05): one charge per purchase, never shared between purchases.
    assert {call.kwargs["idempotency_key"] for call in payment.pay.call_args_list} == set(
        purchases.values_list("id", flat=True)
    )
    assert Ticket.objects.filter(passenger_id=passenger_id).count() == len(keys)
    assert OutboxEvent.objects.filter(event_type="TicketPurchased").count() == len(keys)
