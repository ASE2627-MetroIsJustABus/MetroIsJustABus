"""Unit and integration tests for staff ticket-type management (FR-080, FR-081, FR-101, FR-103)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import LazySettings
from rest_framework.test import APIClient

from purchases.clients import PaymentClient, PaymentOutcome, PaymentResult
from ticket_types import selectors, services
from ticket_types.exceptions import InvalidTicketTypeData, TicketTypeCodeConflict, TicketTypeNotFound
from ticket_types.models import TicketType
from tickets.models import Ticket
from tickets.terms import IssuedTicketTerms, extract_issued_terms, has_preserved_terms

STAFF_TICKET_TYPES_URL = "/api/ticketing/v1/staff/ticket-types"
PUBLIC_CATALOGUE_URL = "/api/ticketing/v1/ticket-types"
PURCHASES_URL = "/api/ticketing/v1/purchases"


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def api_client_for(settings: LazySettings, signing_key: rsa.RSAPrivateKey) -> Callable[[uuid.UUID, str], APIClient]:
    settings.JWT_PUBLIC_KEY = signing_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    settings.JWT_ISSUER = "ticketing-test"
    issuer = settings.JWT_ISSUER

    def build(user_id: uuid.UUID, role: str) -> APIClient:
        token = jwt.encode(
            {
                "sub": str(user_id),
                "role": role,
                "iss": issuer,
                "exp": datetime.now(UTC) + timedelta(minutes=5),
            },
            signing_key,
            algorithm="RS256",
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return client

    return build


@pytest.fixture
def staff_client(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> APIClient:
    return api_client_for(uuid.uuid4(), "staff")


@pytest.fixture
def passenger_client(api_client_for: Callable[[uuid.UUID, str], APIClient]) -> APIClient:
    return api_client_for(uuid.uuid4(), "passenger")


@pytest.fixture
def payment(monkeypatch: pytest.MonkeyPatch) -> Mock:
    client = Mock(spec=PaymentClient)
    client.pay.return_value = PaymentResult(PaymentOutcome.APPROVED, payment_id=str(uuid.uuid4()))
    monkeypatch.setattr("purchases.api.views.get_payment_client", lambda: client)
    return client


@pytest.mark.unit
@pytest.mark.req("FR-080")
def test_validate_ticket_type_terms_accepts_supported_rules_and_returns_deep_copy() -> None:
    """Verify supported validity rules validate cleanly and caller mutations do not leak."""
    raw = {
        "journeys": 10,
        "period_minutes": 1440,
        "valid_from": "2026-12-01T00:00:00Z",
        "expires_at": "2026-12-31T23:59:59Z",
        "allowed_stop_ids": ["stop-a", "stop-b"],
    }
    validated = services.validate_ticket_type_terms(raw)
    assert validated == raw
    raw["allowed_stop_ids"].append("stop-c")
    assert validated["allowed_stop_ids"] == ["stop-a", "stop-b"]


@pytest.mark.unit
@pytest.mark.req("FR-080")
@pytest.mark.parametrize(
    "bad_terms",
    [
        ["not-a-dict"],
        {"journeys": 0},
        {"journeys": -2},
        {"journeys": True},
        {"period_minutes": 0},
        {"period_minutes": False},
        {"valid_from": "not-a-timestamp"},
        {"expires_at": ""},
        {"valid_from": "2026-12-10T10:00:00Z", "expires_at": "2026-12-10T10:00:00Z"},
        {"valid_from": "2026-12-10T12:00:00Z", "expires_at": "2026-12-10T10:00:00Z"},
        {"allowed_stop_ids": []},
        {"allowed_stop_ids": "stop-a"},
        {"allowed_stop_ids": ["  "]},
    ],
)
def test_validate_ticket_type_terms_rejects_invalid_configurations(bad_terms: object) -> None:
    """Verify invalid validity periods, journey counts, or stop restrictions raise InvalidTicketTypeData."""
    with pytest.raises(InvalidTicketTypeData):
        services.validate_ticket_type_terms(bad_terms)


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.req("FR-080")
def test_create_update_and_retire_ticket_type_services() -> None:
    """Verify service-level creation, duplicate-code conflict, edit validation, and idempotent retirement."""
    created = services.create_ticket_type(
        services.TicketTypeCreate(
            code="WEEK_PASS",
            name="Weekly pass",
            description="Unlimited journeys for 7 days.",
            price_cents=1800,
            currency="EUR",
            terms={"period_minutes": 10080},
        )
    )
    assert created.status == TicketType.Status.ACTIVE

    with pytest.raises(TicketTypeCodeConflict):
        services.create_ticket_type(
            services.TicketTypeCreate(
                code="WEEK_PASS",
                name="Duplicate",
                description="Duplicate code.",
                price_cents=100,
            )
        )

    with pytest.raises(InvalidTicketTypeData):
        services.update_ticket_type(created.id, services.TicketTypeUpdate(name="Valid Name", price_cents=-1))
    created.refresh_from_db()
    assert created.name == "Weekly pass"

    updated = services.update_ticket_type(
        created.id,
        services.TicketTypeUpdate(price_cents=2000, terms={"period_minutes": 10080, "journeys": 40}),
    )
    assert updated.price_cents == 2000
    assert updated.terms == {"period_minutes": 10080, "journeys": 40}

    retired = services.retire_ticket_type(created.id)
    assert retired.status == TicketType.Status.RETIRED
    assert services.retire_ticket_type(created.id).status == TicketType.Status.RETIRED
    assert list(selectors.active_ticket_types()) == []
    assert [t.code for t in selectors.list_all_ticket_types(status=TicketType.Status.RETIRED)] == ["WEEK_PASS"]

    with pytest.raises(TicketTypeNotFound):
        services.update_ticket_type(uuid.uuid4(), services.TicketTypeUpdate(price_cents=100))
    with pytest.raises(TicketTypeNotFound):
        services.retire_ticket_type(uuid.uuid4())


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.req("FR-080")
@pytest.mark.req("FR-101")
def test_staff_ticket_type_endpoints_deny_visitors_and_passengers(
    passenger_client: APIClient,
) -> None:
    """Verify visitors (401) and passengers (403) are denied on every staff ticket-type route."""
    ticket_type = TicketType.objects.create(
        code="RBAC_TYPE",
        name="RBAC Type",
        description="RBAC test ticket.",
        price_cents=200,
        currency="EUR",
        terms={"journeys": 1},
    )
    visitor = APIClient()
    endpoints = [
        ("get", STAFF_TICKET_TYPES_URL, None),
        (
            "post",
            STAFF_TICKET_TYPES_URL,
            {"code": "NEW", "name": "New", "description": "Desc", "priceCents": 100},
        ),
        ("get", f"{STAFF_TICKET_TYPES_URL}/{ticket_type.id}", None),
        ("patch", f"{STAFF_TICKET_TYPES_URL}/{ticket_type.id}", {"priceCents": 300}),
        ("post", f"{STAFF_TICKET_TYPES_URL}/{ticket_type.id}/retire", None),
    ]
    for method, url, payload in endpoints:
        visitor_resp = getattr(visitor, method)(url, payload, format="json")
        assert visitor_resp.status_code == 401
        assert visitor_resp.json()["error"]["code"] == "NOT_AUTHENTICATED"

        passenger_resp = getattr(passenger_client, method)(url, payload, format="json")
        assert passenger_resp.status_code == 403
        assert passenger_resp.json()["error"]["code"] == "PERMISSION_DENIED"


@pytest.mark.unit
@pytest.mark.req("FR-048")
@pytest.mark.req("FR-080")
@pytest.mark.parametrize(
    "bad_terms",
    [
        {"journey": 3, "max_rides_per_day": 2},
        {"journeys": 3, "journey": 3},
        {"period_minutes": 60, "unlimited": True},
        {"": 1},
    ],
)
def test_validate_ticket_type_terms_rejects_unknown_keys(bad_terms: dict[str, object]) -> None:
    """Verify terms keys the validity evaluator does not know are rejected instead of silently ignored."""
    with pytest.raises(InvalidTicketTypeData, match="unsupported keys"):
        services.validate_ticket_type_terms(bad_terms)


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.req("FR-048")
@pytest.mark.req("FR-080")
def test_staff_api_rejects_unknown_terms_keys_on_create_and_update(staff_client: APIClient) -> None:
    """Verify a typo in terms answers 422 on create and edit and stores nothing (MET-196)."""
    typo_terms = {"journey": 3, "max_rides_per_day": 2}

    create_resp = staff_client.post(
        STAFF_TICKET_TYPES_URL,
        {
            "code": "TYPO_3",
            "name": "3-Journey Pass",
            "description": "Intended for 3 journeys.",
            "priceCents": 450,
            "currency": "EUR",
            "terms": typo_terms,
        },
        format="json",
    )
    assert create_resp.status_code == 422
    assert create_resp.json()["error"]["code"] == "INVALID_TICKET_TYPE_DATA"
    assert not TicketType.objects.filter(code="TYPO_3").exists()

    existing = TicketType.objects.create(
        code="GOOD_3",
        name="3-Journey Pass",
        description="Valid for 3 journeys.",
        price_cents=450,
        currency="EUR",
        terms={"journeys": 3},
    )
    update_resp = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{existing.id}",
        {"priceCents": 500, "terms": typo_terms},
        format="json",
    )
    assert update_resp.status_code == 422
    assert update_resp.json()["error"]["code"] == "INVALID_TICKET_TYPE_DATA"
    existing.refresh_from_db()
    assert existing.terms == {"journeys": 3}
    assert existing.price_cents == 450


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.req("FR-080")
@pytest.mark.req("FR-081")
@pytest.mark.req("FR-103")
def test_staff_create_edit_and_retire_flow_preserves_issued_ticket_terms(
    staff_client: APIClient,
    passenger_client: APIClient,
    payment: Mock,
) -> None:
    """Verify staff CRUD updates public catalogue availability while issued tickets retain purchase-time terms."""
    create_resp = staff_client.post(
        STAFF_TICKET_TYPES_URL,
        {
            "code": "COMMUTER_5",
            "name": "5-Journey Pass",
            "description": "Valid for 5 journeys.",
            "priceCents": 750,
            "currency": "EUR",
            "terms": {"journeys": 5},
        },
        format="json",
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    type_id = created["id"]
    assert created["status"] == "ACTIVE"
    assert created["terms"] == {"journeys": 5}

    catalogue_codes = [item["code"] for item in APIClient().get(PUBLIC_CATALOGUE_URL).json()["results"]]
    assert "COMMUTER_5" in catalogue_codes

    # Passenger purchases a ticket before the staff edit.
    buy_before = passenger_client.post(
        PURCHASES_URL,
        {"ticketTypeId": type_id, "expectedPriceCents": 750, "paymentMethodToken": "tok_ok"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert buy_before.status_code == 201
    old_ticket = Ticket.objects.get(id=buy_before.json()["ticketId"])
    expected_old_terms = IssuedTicketTerms(price_cents=750, currency="EUR", terms={"journeys": 5})
    assert extract_issued_terms(old_ticket) == expected_old_terms

    # Staff edits price and journey count; invalid terms return 422.
    bad_edit = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{type_id}",
        {"terms": {"journeys": 0}},
        format="json",
    )
    assert bad_edit.status_code == 422
    assert bad_edit.json()["error"]["code"] == "INVALID_TICKET_TYPE_DATA"

    edit_resp = staff_client.patch(
        f"{STAFF_TICKET_TYPES_URL}/{type_id}",
        {"priceCents": 900, "terms": {"journeys": 8}},
        format="json",
    )
    assert edit_resp.status_code == 200
    assert edit_resp.json()["priceCents"] == 900
    assert edit_resp.json()["terms"] == {"journeys": 8}

    old_ticket.refresh_from_db()
    assert has_preserved_terms(old_ticket, expected_old_terms)

    # New purchase reflects updated terms; old price is rejected with 422 PRICE_CHANGED.
    stale_buy = passenger_client.post(
        PURCHASES_URL,
        {"ticketTypeId": type_id, "expectedPriceCents": 750, "paymentMethodToken": "tok_ok"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert stale_buy.status_code == 422
    assert stale_buy.json()["error"]["code"] == "PRICE_CHANGED"

    buy_after = passenger_client.post(
        PURCHASES_URL,
        {"ticketTypeId": type_id, "expectedPriceCents": 900, "paymentMethodToken": "tok_ok"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert buy_after.status_code == 201
    new_ticket = Ticket.objects.get(id=buy_after.json()["ticketId"])
    assert extract_issued_terms(new_ticket) == IssuedTicketTerms(
        price_cents=900,
        currency="EUR",
        terms={"journeys": 8},
    )

    # Staff retires the ticket type: removed from public catalogue and future purchases, retained for staff.
    retire_resp = staff_client.post(f"{STAFF_TICKET_TYPES_URL}/{type_id}/retire", format="json")
    assert retire_resp.status_code == 200
    assert retire_resp.json()["status"] == "RETIRED"

    assert [item["code"] for item in APIClient().get(PUBLIC_CATALOGUE_URL).json()["results"]] == []
    staff_retired = staff_client.get(f"{STAFF_TICKET_TYPES_URL}?status=RETIRED")
    assert staff_retired.status_code == 200
    assert [item["id"] for item in staff_retired.json()["results"]] == [type_id]

    retired_buy = passenger_client.post(
        PURCHASES_URL,
        {"ticketTypeId": type_id, "expectedPriceCents": 900, "paymentMethodToken": "tok_ok"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert retired_buy.status_code == 422
    assert retired_buy.json()["error"]["code"] == "TICKET_TYPE_NOT_AVAILABLE"
    assert has_preserved_terms(old_ticket, expected_old_terms)
