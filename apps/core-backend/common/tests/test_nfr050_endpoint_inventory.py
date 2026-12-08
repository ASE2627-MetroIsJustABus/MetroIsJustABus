"""NFR-050: every endpoint is either protected by authentication and role on the server, or explicitly public.

Walks the URL resolver and lists every DRF view and HTTP method. An endpoint needs either a role permission class
from PROTECTING, or an entry in PUBLIC with a reason. A new endpoint without that decision fails this test.
Every protected endpoint must answer an anonymous visitor with 401. Role and cross-account behaviour is proved
by the tests listed in docs/testing/nfr-050-authz-matrix.md.
"""

import re
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver, get_resolver
from rest_framework.test import APIClient
from rest_framework.views import APIView

pytestmark = [pytest.mark.req("NFR-050")]

PROTECTING = {"DenyAll", "IsAuthenticatedRole", "IsPassenger", "IsStaff"}

# (route, METHOD) -> reason. "*" marks plain Django views (no DRF permission classes).
PUBLIC: dict[tuple[str, str], str] = {
    ("health/live", "*"): "liveness probe, no data (NFR-071)",
    ("health/ready", "*"): "readiness probe, reports only which dependency is unavailable (NFR-071)",
    ("metrics", "*"): "Prometheus scrape, not proxied by nginx; restricting it on the dev VM is open (MET-126)",
    ("api/core/v1/schema", "GET"): "OpenAPI schema (SERVE_PERMISSIONS)",
    (
        "api/core/v1/auth/register",
        "POST",
    ): "visitors register before holding a token; role forced to passenger (FR-020)",
    ("api/core/v1/auth/login", "POST"): "visitors sign in to obtain a token (FR-021)",
    ("api/core/v1/auth/jwks", "GET"): "public verification keys, not secret",
    ("api/core/v1/lines", "GET"): "public consultation (FR-001, FR-024)",
    ("api/core/v1/lines/<uuid:line_id>/stops", "GET"): "public consultation (FR-002, FR-024)",
    ("api/core/v1/stops", "GET"): "public consultation (FR-001, FR-024)",
    ("api/core/v1/stops/<uuid:stop_id>/lines", "GET"): "public consultation (FR-003, FR-024)",
    ("api/core/v1/lines/<uuid:line_id>/schedule", "GET"): "public consultation (FR-004, FR-024)",
    ("api/core/v1/stops/<uuid:stop_id>/departures", "GET"): "public consultation (FR-005, FR-024)",
    ("api/core/v1/disruptions", "GET"): "public disruption information (FR-010, FR-024)",
    ("api/core/v1/disruptions/<uuid:disruption_id>", "GET"): "public disruption information (FR-010, FR-024)",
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
