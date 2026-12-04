"""HTTP client driving ticketing-service validation endpoints (FR-040, A-05, A-13)."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from metro_common.correlation import HEADER as CORRELATION_HEADER
from metro_common.correlation import get_correlation_id

logger = structlog.get_logger(__name__)

VALIDATIONS_PATH = "/api/ticketing/v1/validations"
IDEMPOTENCY_HEADER = "Idempotency-Key"


class ValidatorSimulatorError(RuntimeError):
    """Base error raised when driving the ticketing-service validation API fails."""


class AuthenticationError(ValidatorSimulatorError):
    """Raised when the validator device token is missing or rejected with 401."""


class ApiRequestError(ValidatorSimulatorError):
    """Raised when ticketing-service rejects a request with an unexpected HTTP status."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def format_iso_utc(value: datetime | str) -> str:
    """Normalize a datetime or ISO string to an ISO-8601 UTC string."""
    if isinstance(value, str):
        return value
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def extract_error_details(response: httpx.Response) -> tuple[str, str]:
    """Extract the structured error code and message from a failed HTTP response."""
    try:
        payload = response.json()
    except ValueError:
        return "HTTP_ERROR", response.text or f"HTTP {response.status_code}"
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        code = str(err.get("code") or "HTTP_ERROR")
        message = str(err.get("message") or f"HTTP {response.status_code}")
        return code, message
    return "HTTP_ERROR", f"HTTP {response.status_code}"


def build_validation_payload(
    *,
    ticket_id: str,
    validator_id: str,
    used_at: datetime | str,
) -> dict[str, str]:
    """Build the entrance validation payload without line or trip identifiers (A-13)."""
    return {
        "ticketId": ticket_id,
        "validatorId": validator_id,
        "usedAt": format_iso_utc(used_at),
    }


class ValidatorSimClient:
    """Client simulating a fixed entrance validator calling ticketing-service."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._client = httpx.Client(base_url=self._base_url, timeout=timeout, transport=transport)
        self._default_correlation_id = correlation_id or f"vsim-{uuid.uuid4()}"

    def __enter__(self) -> "ValidatorSimClient":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    @property
    def correlation_id(self) -> str:
        """Return the active correlation ID for outbound requests."""
        return get_correlation_id() or self._default_correlation_id

    def _headers(self, *, idempotency_key: str | None = None) -> dict[str, str]:
        """Build authorization, correlation, and optional idempotency headers for a validator request."""
        if not self._token:
            raise AuthenticationError("Validator device token is required.")
        headers = {
            "Authorization": f"Bearer {self._token}",
            CORRELATION_HEADER: self.correlation_id,
        }
        if idempotency_key is not None:
            headers[IDEMPOTENCY_HEADER] = idempotency_key
        return headers

    def validate_ticket(
        self,
        *,
        ticket_id: str,
        validator_id: str,
        used_at: datetime | str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Submit an entrance validation request and return the parsed decision."""
        timestamp = used_at if used_at is not None else datetime.now(UTC)
        payload = build_validation_payload(
            ticket_id=ticket_id,
            validator_id=validator_id,
            used_at=timestamp,
        )
        response = self._client.post(
            VALIDATIONS_PATH,
            json=payload,
            headers=self._headers(idempotency_key=idempotency_key),
        )
        if response.status_code == 401:
            _, message = extract_error_details(response)
            raise AuthenticationError(message)
        if response.status_code >= 400:
            code, message = extract_error_details(response)
            raise ApiRequestError(response.status_code, code, message)
        logger.info("validation_submitted", validator_id=validator_id, result=response.json().get("result"))
        return dict(response.json())
