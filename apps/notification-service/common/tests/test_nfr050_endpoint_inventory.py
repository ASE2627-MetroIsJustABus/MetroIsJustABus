"""NFR-050: every endpoint is either protected by authentication and role on the server, or explicitly public.

Walks the URL resolver and lists every DRF view and HTTP method. An endpoint needs either a role permission class
from PROTECTING, or an entry in PUBLIC with a reason. A new endpoint without that decision fails this test.
Every protected endpoint must answer an anonymous visitor with 401 and enforce passenger, staff, and cross-account
boundaries (FR-100, FR-101, FR-102).
"""

import re
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient
from rest_framework.views import APIView

from inbox.services import create_inbox_notification
from subscriptions.models import EntityType
from subscriptions.services import create_subscription

pytestmark = [pytest.mark.req("NFR-050")]

PROTECTING = {"DenyAll", "IsPassenger", "IsStaff"}

# (route, METHOD) -> reason. "*" marks plain Django views (no DRF permission classes).
PUBLIC: dict[tuple[str, str], str] = {
    ("health/live", "*"): "liveness probe, no data (NFR-071)",
    (
        "health/version",
        "*",
    ): "build identity only: revision, CI run id, build time, image; format-checked values (NFR-094)",
    ("health/ready", "*"): "readiness probe, reports only which dependency is unavailable (NFR-071)",
    ("metrics", "*"): "Prometheus scrape, not proxied by nginx; restricting it on the dev VM is open (MET-126)",
    ("api/notifications/v1/schema", "GET"): "OpenAPI schema (SERVE_PERMISSIONS)",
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


@pytest.mark.django_db
@pytest.mark.req("NFR-050")
@pytest.mark.req("FR-100")
@pytest.mark.req("FR-101")
def test_staff_is_denied_on_every_passenger_and_deny_all_endpoint(
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    staff = staff_client(uuid.uuid4())
    _, protected = _decisions()
    checked = 0
    wrong: list[str] = []
    for route, method, view in protected:
        names = {cls.__name__ for cls in getattr(view, "permission_classes", [])}
        if names <= {"IsPassenger", "DenyAll"}:
            checked += 1
            response = getattr(staff, method.lower())(_concrete(route), {}, format="json")
            if response.status_code != 403:
                wrong.append(f"{method} /{route} -> {response.status_code}")
    assert checked > 0, "no passenger-protected endpoints found"
    assert not wrong, "staff not rejected with 403:\n" + "\n".join(wrong)


@pytest.mark.django_db
@pytest.mark.req("NFR-050")
@pytest.mark.req("FR-100")
@pytest.mark.req("FR-101")
@pytest.mark.req("FR-102")
def test_passenger_access_and_cross_account_isolation(
    passenger_client: Callable[[uuid.UUID], APIClient],
    staff_client: Callable[[uuid.UUID], APIClient],
) -> None:
    passenger_a_id = uuid.uuid4()
    passenger_b_id = uuid.uuid4()
    passenger_a = passenger_client(passenger_a_id)
    passenger_b = passenger_client(passenger_b_id)
    staff = staff_client(uuid.uuid4())

    sub_a = create_subscription(passenger_id=passenger_a_id, entity_type=EntityType.LINE, entity_id="L-NFR050")
    notif_a, _ = create_inbox_notification(
        passenger_id=passenger_a_id,
        event_id=uuid.uuid4(),
        title="Private NFR050 Alert",
        body="Secret body for passenger A",
        change_type="DISRUPTION",
        entity_type=EntityType.LINE,
        entity_id="L-NFR050",
    )

    # Owner passenger is allowed; staff is denied.
    assert len(passenger_a.get("/api/notifications/v1/subscriptions").json()["items"]) == 1
    assert len(passenger_a.get("/api/notifications/v1/inbox").json()["items"]) == 1
    assert staff.get("/api/notifications/v1/subscriptions").status_code == 403
    assert staff.get("/api/notifications/v1/inbox").status_code == 403

    # Cross-account isolation: passenger B cannot list or mutate passenger A's resources.
    spoofed_subs = passenger_b.get(f"/api/notifications/v1/subscriptions?passengerId={passenger_a_id}")
    assert spoofed_subs.status_code == 200
    assert spoofed_subs.json()["items"] == []
    spoofed_inbox = passenger_b.get(f"/api/notifications/v1/inbox?passengerId={passenger_a_id}")
    assert spoofed_inbox.status_code == 200
    assert spoofed_inbox.json()["items"] == []
    assert "Secret body for passenger A" not in spoofed_inbox.content.decode("utf-8")

    assert (
        passenger_b.patch(
            f"/api/notifications/v1/subscriptions/{sub_a.id}", {"active": False}, format="json"
        ).status_code
        == 404
    )
    assert passenger_b.delete(f"/api/notifications/v1/subscriptions/{sub_a.id}").status_code == 404
    assert passenger_b.post(f"/api/notifications/v1/inbox/{notif_a.id}/read").status_code == 404
