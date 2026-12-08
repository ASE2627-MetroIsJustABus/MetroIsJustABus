import uuid
from datetime import datetime
from typing import Any

from common.clock import to_iso
from purchases.models import Purchase


def find_purchase_by_key(passenger_id: uuid.UUID, idempotency_key: uuid.UUID) -> Purchase | None:
    return Purchase.objects.filter(passenger_id=passenger_id, idempotency_key=idempotency_key).first()


def find_purchase_for_passenger(purchase_id: uuid.UUID, passenger_id: uuid.UUID) -> Purchase | None:
    """Another passenger's purchase is reported as not found (PUR-FR-13)."""
    return Purchase.objects.filter(id=purchase_id, passenger_id=passenger_id).first()


def purchase_body(purchase: Purchase, *, ticket_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Public representation of a purchase (design §5.1)."""
    body: dict[str, Any] = {
        "id": str(purchase.id),
        "status": purchase.status,
        "ticketTypeId": str(purchase.ticket_type_id),
        "priceCents": purchase.price_cents,
        "currency": purchase.currency,
        "createdAt": to_iso(purchase.created_at),
    }
    if purchase.status == Purchase.Status.COMPLETED:
        if ticket_id is None:
            ticket_id = purchase.tickets.values_list("id", flat=True).get()
        body["ticketId"] = str(ticket_id)
        if purchase.completed_at is not None:
            body["completedAt"] = to_iso(purchase.completed_at)
    if purchase.status == Purchase.Status.FAILED:
        body["failureCode"] = purchase.failure_code
    return body


def ticket_sales_by_type(
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    ticket_type_id: uuid.UUID | None = None,
    ticket_type_status: str | None = None,
) -> dict[str, Any]:
    """Aggregate completed ticket sales and frozen minor-unit revenue per ticket type and currency in SQL (FR-083)."""
    from django.db.models import Count, Sum

    from ticket_types.models import TicketType
    from tickets.models import Ticket

    types_qs = TicketType.objects.all().order_by("code", "id")
    if ticket_type_id is not None:
        types_qs = types_qs.filter(id=ticket_type_id)
    if ticket_type_status is not None:
        types_qs = types_qs.filter(status=ticket_type_status)
    ticket_types = list(types_qs)
    type_ids = [tt.id for tt in ticket_types]

    sales_by_type: dict[uuid.UUID, list[tuple[str, int, int]]] = {}
    if type_ids:
        tickets_qs = Ticket.objects.filter(
            ticket_type_id__in=type_ids,
            purchase__status=Purchase.Status.COMPLETED,
        )
        if start is not None:
            tickets_qs = tickets_qs.filter(issued_at__gte=start)
        if end is not None:
            tickets_qs = tickets_qs.filter(issued_at__lte=end)

        grouped_rows = (
            tickets_qs.values("ticket_type_id", "currency")
            .annotate(tickets_sold=Count("id"), gross_revenue_cents=Sum("price_cents"))
            .order_by("ticket_type_id", "currency")
        )
        for row in grouped_rows:
            sales_by_type.setdefault(row["ticket_type_id"], []).append(
                (
                    str(row["currency"]),
                    int(row["tickets_sold"] or 0),
                    int(row["gross_revenue_cents"] or 0),
                )
            )

    items: list[dict[str, Any]] = []
    currency_totals: dict[str, list[int]] = {}
    for tt in ticket_types:
        recorded = sales_by_type.get(tt.id)
        if not recorded:
            items.append(
                {
                    "ticketTypeId": str(tt.id),
                    "ticketTypeCode": tt.code,
                    "ticketTypeName": tt.name,
                    "ticketTypeStatus": tt.status,
                    "currentPriceCents": tt.price_cents,
                    "currency": tt.currency,
                    "ticketsSold": 0,
                    "grossRevenueCents": 0,
                }
            )
            continue
        for currency, sold, revenue in recorded:
            totals_pair = currency_totals.setdefault(currency, [0, 0])
            totals_pair[0] += sold
            totals_pair[1] += revenue
            items.append(
                {
                    "ticketTypeId": str(tt.id),
                    "ticketTypeCode": tt.code,
                    "ticketTypeName": tt.name,
                    "ticketTypeStatus": tt.status,
                    "currentPriceCents": tt.price_cents if currency == tt.currency else None,
                    "currency": currency,
                    "ticketsSold": sold,
                    "grossRevenueCents": revenue,
                }
            )

    items.sort(
        key=lambda item: (
            -item["ticketsSold"],
            -item["grossRevenueCents"],
            item["ticketTypeCode"],
            item["currency"],
        )
    )
    basis = "PERIOD" if (start is not None or end is not None) else "ALL_TIME"
    return {
        "grouping": ["ticketTypeId", "currency"],
        "period": {
            "basis": basis,
            "from": to_iso(start) if start is not None else None,
            "to": to_iso(end) if end is not None else None,
        },
        "totals": {
            "totalTicketsSold": sum(pair[0] for pair in currency_totals.values()),
            "revenueByCurrency": [
                {
                    "currency": currency,
                    "ticketsSold": currency_totals[currency][0],
                    "grossRevenueCents": currency_totals[currency][1],
                }
                for currency in sorted(currency_totals)
            ],
        },
        "items": items,
    }
