"""NFR-050: every endpoint is either protected by authentication and role on the server, or explicitly public.

Walks the URL resolver and lists every DRF view and HTTP method. An endpoint needs either a role permission class
from PROTECTING, or an entry in PUBLIC with a reason. A new endpoint without that decision fails this test.
Every protected endpoint must answer an anonymous visitor with 401 and enforce passenger, staff, validator, and
cross-account boundaries (FR-100, FR-101, FR-102).
"""

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import LazySettings
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient
from rest_framework.views import APIView

from purchases.models import Purchase
from ticket_types.models import TicketType
from tickets.models import Ticket

pytestmark = [pytest.mark.req("NFR-050")]

PROTECTING = {"DenyAll", "IsPassenger", "IsStaff", "IsValidatorDevice"}

# (route, METHOD) -> reason. "*" marks plain Django views (no DRF permission classes).
PUBLIC: dict[tuple[str, str], str] = {
    ("health/live", "*"): "liveness probe, no data (NFR-071)",
    (
        "health/version",
        "*",
    ): "build identity only: revision, CI run id, build time, image; format-checked values (NFR-094)",
    ("health/ready", "*"): "readiness probe, reports only which dependency is unavailable (NFR-071)",
    ("metrics", "*"): "Prometheus scrape, not proxied by nginx; restricting it on the dev VM is open (MET-126)",
    ("api/ticketing/v1/schema", "GET"): "OpenAPI schema (SERVE_PERMISSIONS)",
    ("api/ticketing/v1/ticket-types", "GET"): "public price list before purchase (N-01, FR-031)",
}


def _routes(patterns: list[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    for entry in patterns:
        if isinstance(entry, URLResolver):
            yield from _routes(entry.url_patterns, f"{prefix}{entry.pattern}")
        elif isinstance(entry, URLPattern):
            yield f"{prefix}{entry.pattern}", entry.callback


def endpoints() -> list[tuple[str, str, Any]]:
    """Every (route, METHOD, view) the service exposes; plain Django views are reported with method '*'."""
    found: list[tuple[str, str, Any]] = []
    for route, callback in _routes(get_resolver().url_patterns):
        view = getattr(callback, "view_class", None) or getattr(callback, "cls", None)
        if view is None or not issubclass(view, APIView):
            found.append((route, "*", callback))
            continue
        for method in view.http_method_names:
            if method not in ("head", "options", "trace") and hasattr(view, method):
                found.append((route, method.upper(), view))
    return found


def _concrete(route: str) -> str:
    def value(match: re.Match[str]) -> str:
        return {"uuid": str(uuid.uuid4()), "int": "1"}.get(match.group(1) or "str", "x")

    return "/" + re.sub(r"<(?:(\w+):)?\w+>", value, route)


def _decisions() -> tuple[list[str], list[tuple[str, str, Any]]]:
    unprotected: list[str] = []
    protected: list[tuple[str, str, Any]] = []
    for route, method, view in endpoints():
        if (route, method) in PUBLIC:
            continue
        names = {cls.__name__ for cls in getattr(view, "permission_classes", [])}
        if method == "*" or not names or not names <= PROTECTING:
            unprotected.append(f"{method} /{route} (permissions: {sorted(names) or 'none'})")
        else:
            protected.append((route, method, view))
    return unprotected, protected


def test_every_endpoint_is_protected_by_role_or_explicitly_public() -> None:
    unprotected, _ = _decisions()
    assert not unprotected, (
        "Endpoints without an authorization decision (add a role permission class, or list them in PUBLIC "
        "with a reason):\n" + "\n".join(unprotected)
    )


def test_public_allowlist_has_no_stale_entries() -> None:
    existing = {(route, method) for route, method, _ in endpoints()}
    assert not set(PUBLIC) - existing, f"PUBLIC lists endpoints that no longer exist: {sorted(set(PUBLIC) - existing)}"


@pytest.mark.django_db
def test_visitor_gets_401_on_every_protected_endpoint() -> None:
    client = APIClient()
    wrong: list[str] = []
    _, protected = _decisions()
    for route, method, _view in protected:
        response = getattr(client, method.lower())(_concrete(route), {}, format="json")
        if response.status_code != 401:
            wrong.append(f"{method} /{route} -> {response.status_code}")
    assert protected, "no protected endpoints found; the inventory is not walking the URLconf"
    assert not wrong, "visitor not rejected with 401:\n" + "\n".join(wrong)


_TEST_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_TEST_PUBLIC_PEM = _TEST_KEY.public_key().public_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PublicFormat.SubjectPublicKeyInfo,
)


def _jwt_client(settings: LazySettings, *, user_id: uuid.UUID, role: str) -> APIClient:
    settings.JWT_PUBLIC_KEY = _TEST_PUBLIC_PEM
    settings.JWT_ISSUER = "ticketing-nfr050-test"
    token = jwt.encode(
        {
            "sub": str(user_id),
            "role": role,
            "iss": settings.JWT_ISSUER,
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        _TEST_KEY,
        algorithm="RS256",
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


@pytest.mark.django_db
@pytest.mark.req("NFR-050")
@pytest.mark.req("FR-100")
@pytest.mark.req("FR-101")
def test_passenger_and_staff_role_boundaries_on_every_protected_endpoint(settings: LazySettings) -> None:
    settings.VALIDATOR_TOKEN = "nfr050-validator-token"
    passenger = _jwt_client(settings, user_id=uuid.uuid4(), role="passenger")
    staff = _jwt_client(settings, user_id=uuid.uuid4(), role="staff")
    _, protected = _decisions()
    wrong: list[str] = []
    seen_buckets: set[str] = set()

    for route, method, view in protected:
        names = {cls.__name__ for cls in getattr(view, "permission_classes", [])}
        if names <= {"IsStaff", "DenyAll"}:
            seen_buckets.add("staff")
            resp = getattr(passenger, method.lower())(_concrete(route), {}, format="json")
            if resp.status_code != 403:
                wrong.append(f"passenger {method} /{route} -> {resp.status_code}")
        elif names <= {"IsPassenger", "DenyAll"}:
            seen_buckets.add("passenger")
            resp = getattr(staff, method.lower())(_concrete(route), {}, format="json")
            if resp.status_code != 403:
                wrong.append(f"staff {method} /{route} -> {resp.status_code}")
        elif names == {"IsValidatorDevice"}:
            seen_buckets.add("validator")
            for role, client in (("passenger", passenger), ("staff", staff)):
                resp = getattr(client, method.lower())(_concrete(route), {}, format="json")
                if resp.status_code != 401:
                    wrong.append(f"{role} {method} /{route} -> {resp.status_code}")

    assert seen_buckets == {"staff", "passenger", "validator"}
    assert not wrong, "unexpected role boundary responses:\n" + "\n".join(wrong)


@pytest.mark.django_db
@pytest.mark.req("NFR-050")
@pytest.mark.req("FR-100")
@pytest.mark.req("FR-101")
@pytest.mark.req("FR-102")
def test_representative_role_access_and_cross_account_isolation(settings: LazySettings) -> None:
    passenger_a_id = uuid.uuid4()
    passenger_b_id = uuid.uuid4()
    visitor = APIClient()
    passenger_a = _jwt_client(settings, user_id=passenger_a_id, role="passenger")
    passenger_b = _jwt_client(settings, user_id=passenger_b_id, role="passenger")
    staff = _jwt_client(settings, user_id=uuid.uuid4(), role="staff")

    now = datetime.now(UTC)
    ticket_type = TicketType.objects.create(
        code=f"NFR050-{uuid.uuid4().hex[:6]}",
        name="Single",
        description="Single journey",
        price_cents=150,
        currency="EUR",
        terms={"journeys": 1},
    )
    purchase = Purchase.objects.create(
        passenger_id=passenger_a_id,
        idempotency_key=uuid.uuid4(),
        request_fingerprint="nfr050-fp",
        ticket_type=ticket_type,
        terms_snapshot=ticket_type.terms,
        price_cents=ticket_type.price_cents,
        currency=ticket_type.currency,
        payment_method_token="tok_nfr050",
        status=Purchase.Status.COMPLETED,
        payment_id=f"pay_{uuid.uuid4()}",
        next_attempt_at=now,
        completed_at=now,
        response_status=201,
        response_body={},
        correlation_id="nfr050-corr",
    )
    ticket = Ticket.objects.create(
        purchase=purchase,
        passenger_id=passenger_a_id,
        ticket_type=ticket_type,
        terms_snapshot=purchase.terms_snapshot,
        price_cents=purchase.price_cents,
        currency=purchase.currency,
        status=Ticket.Status.ISSUED,
        issued_at=now,
    )

    # Representative allowed operations per role.
    assert visitor.get("/api/ticketing/v1/ticket-types").status_code == 200
    assert passenger_a.get("/api/ticketing/v1/tickets").status_code == 200
    assert passenger_a.get(f"/api/ticketing/v1/tickets/{ticket.id}").status_code == 200
    assert passenger_a.get(f"/api/ticketing/v1/purchases/{purchase.id}").status_code == 200
    assert staff.get("/api/ticketing/v1/staff/ticket-types").status_code == 200

    # Cross-account isolation: passenger B cannot see or access passenger A's resources.
    spoofed_list = passenger_b.get(f"/api/ticketing/v1/tickets?passengerId={passenger_a_id}")
    assert spoofed_list.status_code == 200
    assert spoofed_list.json()["results"] == []
    assert passenger_b.get(f"/api/ticketing/v1/tickets/{ticket.id}").status_code == 404
    assert passenger_b.get(f"/api/ticketing/v1/purchases/{purchase.id}").status_code == 404
