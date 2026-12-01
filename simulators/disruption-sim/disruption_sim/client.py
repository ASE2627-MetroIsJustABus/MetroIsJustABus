"""HTTP client driving core-backend staff disruption endpoints (FR-096, ADR A-02)."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx
import structlog
from metro_common.correlation import HEADER as CORRELATION_HEADER
from metro_common.correlation import get_correlation_id

logger = structlog.get_logger(__name__)

SIMULATOR_SOURCE = "SIMULATOR"
AUTH_LOGIN_PATH = "/api/core/v1/auth/login"
STAFF_DISRUPTIONS_PATH = "/api/core/v1/staff/disruptions"
PASSENGER_DISRUPTIONS_PATH = "/api/core/v1/disruptions"
LINES_PATH = "/api/core/v1/lines"
STOPS_PATH = "/api/core/v1/stops"


class DisruptionSimulatorError(RuntimeError):
    """Base error raised when driving the core-backend disruption API fails."""


class AuthenticationError(DisruptionSimulatorError):
    """Raised when login fails or the server rejects credentials with 401."""


class AuthorizationError(DisruptionSimulatorError):
    """Raised when the authenticated user lacks staff permission (403)."""


class ApiRequestError(DisruptionSimulatorError):
    """Raised when core-backend rejects a request with an unexpected HTTP status."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class DisruptionScopeInput:
    """Affected entities attached to a simulated disruption request."""

    line_ids: tuple[str, ...] = field(default_factory=tuple)
    stop_ids: tuple[str, ...] = field(default_factory=tuple)
    trip_ids: tuple[str, ...] = field(default_factory=tuple)

    def to_payload(self) -> dict[str, list[str]]:
        return {
            "lineIds": list(self.line_ids),
            "stopIds": list(self.stop_ids),
            "tripIds": list(self.trip_ids),
        }


def _to_iso_utc(value: datetime | str) -> str:
    if isinstance(value, str):
        return value
    return value.isoformat().replace("+00:00", "Z")


def _extract_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text or f"HTTP {response.status_code}"
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        if isinstance(payload.get("detail"), str):
            return payload["detail"]
    return f"HTTP {response.status_code}"


def _extract_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
        return [item for item in payload["results"] if isinstance(item, dict)]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


class DisruptionSimClient:
    """Client that creates, updates, extends, and closes disruptions via the staff HTTP API."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self._base_url, timeout=timeout, transport=transport)
        self._default_correlation_id = correlation_id or f"dsim-{uuid.uuid4()}"
        self._access_token: str | None = None

    def __enter__(self) -> "DisruptionSimClient":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    @property
    def correlation_id(self) -> str:
        return get_correlation_id() or self._default_correlation_id

    def _headers(self, *, auth: bool = True) -> dict[str, str]:
        headers = {CORRELATION_HEADER: self.correlation_id}
        if auth:
            if not self._access_token:
                raise AuthenticationError("Client is not authenticated; call login() before staff operations.")
            headers["Authorization"] = f"Bearer {self._access_token}"
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        auth: bool = True,
    ) -> Any:
        try:
            response = self._client.request(
                method,
                path,
                json=json,
                params=params,
                headers=self._headers(auth=auth),
            )
        except httpx.HTTPError as exc:
            raise DisruptionSimulatorError(f"Transport failure calling {method} {path}: {exc}") from exc

        if response.status_code == 401:
            raise AuthenticationError(_extract_error_message(response))
        if response.status_code == 403:
            raise AuthorizationError(_extract_error_message(response))
        if response.status_code >= 400:
            raise ApiRequestError(response.status_code, _extract_error_message(response))
        try:
            return response.json()
        except ValueError as exc:
            raise DisruptionSimulatorError(f"Invalid JSON from {method} {path}") from exc

    def login(self, *, email: str, password: str) -> str:
        """Authenticate against /api/core/v1/auth/login with provisioned test staff credentials."""
        data = self._request(
            "POST",
            AUTH_LOGIN_PATH,
            json={"email": email, "password": password},
            auth=False,
        )
        token = data.get("accessToken") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise AuthenticationError("Login response omitted accessToken.")
        self._access_token = token
        logger.info("disruption_sim_authenticated", email=email, correlation_id=self.correlation_id)
        return token

    def create_disruption(
        self,
        *,
        disruption_type: str,
        title: str,
        description: str = "",
        delay_minutes: int | None = None,
        effective_from: datetime | str | None = None,
        effective_to: datetime | str | None = None,
        scope: DisruptionScopeInput | None = None,
    ) -> dict[str, Any]:
        """Create a disruption via POST /api/core/v1/staff/disruptions tagged source=SIMULATOR."""
        body: dict[str, Any] = {
            "type": disruption_type,
            "title": title,
            "description": description,
            "source": SIMULATOR_SOURCE,
            "scope": (scope or DisruptionScopeInput()).to_payload(),
        }
        if delay_minutes is not None:
            body["delayMinutes"] = delay_minutes
        if effective_from is not None:
            body["effectiveFrom"] = _to_iso_utc(effective_from)
        if effective_to is not None:
            body["effectiveTo"] = _to_iso_utc(effective_to)

        result = self._request("POST", STAFF_DISRUPTIONS_PATH, json=body)
        logger.info(
            "disruption_sim_created",
            disruption_id=result.get("id"),
            source=result.get("source"),
            correlation_id=self.correlation_id,
        )
        return dict(result)

    def update_disruption(
        self,
        disruption_id: str,
        *,
        disruption_type: str | None = None,
        title: str | None = None,
        description: str | None = None,
        delay_minutes: int | None = None,
        effective_from: datetime | str | None = None,
        effective_to: datetime | str | None = None,
        scope: DisruptionScopeInput | None = None,
    ) -> dict[str, Any]:
        """Update a disruption via PATCH /api/core/v1/staff/disruptions/{id} with source=SIMULATOR."""
        body: dict[str, Any] = {"source": SIMULATOR_SOURCE}
        if disruption_type is not None:
            body["type"] = disruption_type
        if title is not None:
            body["title"] = title
        if description is not None:
            body["description"] = description
        if delay_minutes is not None:
            body["delayMinutes"] = delay_minutes
        if effective_from is not None:
            body["effectiveFrom"] = _to_iso_utc(effective_from)
        if effective_to is not None:
            body["effectiveTo"] = _to_iso_utc(effective_to)
        if scope is not None:
            body["scope"] = scope.to_payload()

        result = self._request("PATCH", f"{STAFF_DISRUPTIONS_PATH}/{disruption_id}", json=body)
        logger.info(
            "disruption_sim_updated",
            disruption_id=disruption_id,
            version=result.get("version"),
            correlation_id=self.correlation_id,
        )
        return dict(result)

    def extend_disruption(self, disruption_id: str, *, effective_to: datetime | str) -> dict[str, Any]:
        """Extend a disruption period via POST /api/core/v1/staff/disruptions/{id}/extend."""
        result = self._request(
            "POST",
            f"{STAFF_DISRUPTIONS_PATH}/{disruption_id}/extend",
            json={"effectiveTo": _to_iso_utc(effective_to), "source": SIMULATOR_SOURCE},
        )
        logger.info(
            "disruption_sim_extended",
            disruption_id=disruption_id,
            effective_to=result.get("effectiveTo"),
            correlation_id=self.correlation_id,
        )
        return dict(result)

    def close_disruption(self, disruption_id: str) -> dict[str, Any]:
        """Close a disruption via POST /api/core/v1/staff/disruptions/{id}/close."""
        result = self._request(
            "POST",
            f"{STAFF_DISRUPTIONS_PATH}/{disruption_id}/close",
            json={"source": SIMULATOR_SOURCE},
        )
        logger.info(
            "disruption_sim_closed",
            disruption_id=disruption_id,
            status=result.get("status"),
            correlation_id=self.correlation_id,
        )
        return dict(result)

    def get_disruption(self, disruption_id: str) -> dict[str, Any]:
        return dict(self._request("GET", f"{STAFF_DISRUPTIONS_PATH}/{disruption_id}"))

    def get_history(self, disruption_id: str) -> list[dict[str, Any]]:
        payload = self._request("GET", f"{STAFF_DISRUPTIONS_PATH}/{disruption_id}/history")
        return _extract_items(payload)

    def list_passenger_disruptions(self, *, status: str | None = None) -> list[dict[str, Any]]:
        params = {"status": status} if status is not None else None
        payload = self._request("GET", PASSENGER_DISRUPTIONS_PATH, params=params, auth=False)
        return _extract_items(payload)

    def get_passenger_disruption(self, disruption_id: str) -> dict[str, Any]:
        return dict(self._request("GET", f"{PASSENGER_DISRUPTIONS_PATH}/{disruption_id}", auth=False))

    def list_lines(self) -> list[dict[str, Any]]:
        return _extract_items(self._request("GET", LINES_PATH, auth=False))

    def list_stops(self) -> list[dict[str, Any]]:
        return _extract_items(self._request("GET", STOPS_PATH, auth=False))
