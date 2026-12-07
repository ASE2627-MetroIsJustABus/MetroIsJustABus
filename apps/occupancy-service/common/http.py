"""Shared outbound HTTP client with timeouts, bounded idempotent retries, and correlation ID (conventions.md)."""

import random
import time
from collections.abc import Callable

import httpx
from metro_common.correlation import HEADER, get_correlation_id

CONNECT_TIMEOUT_SECONDS = 1.0
READ_TIMEOUT_SECONDS = 3.0
MAX_GET_ATTEMPTS = 3
BASE_BACKOFF_SECONDS = 0.05


class ServiceHttpClient:
    """Wrapper around httpx.Client enforcing connect/read timeouts, X-Correlation-Id, and service auth."""

    def __init__(
        self,
        base_url: str,
        service_token: str = "",
        *,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._service_token = service_token
        self._sleep = sleep_fn
        self._client = httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(READ_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
            transport=transport,
        )

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._service_token:
            headers["Authorization"] = f"Bearer {self._service_token}"
        correlation_id = get_correlation_id()
        if correlation_id:
            headers[HEADER] = correlation_id
        if extra:
            headers.update(extra)
        return headers

    def get_json(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Execute an idempotent GET with at most 3 attempts and exponential backoff + jitter on transient errors."""
        req_headers = self._headers(headers)
        last_exc: httpx.HTTPError | None = None
        for attempt in range(1, MAX_GET_ATTEMPTS + 1):
            try:
                response = self._client.get(path, params=params, headers=req_headers)
                if response.status_code < 500 or attempt == MAX_GET_ATTEMPTS:
                    return response
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == MAX_GET_ATTEMPTS:
                    raise
            backoff = BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)) + random.uniform(0.0, 0.02)
            self._sleep(backoff)
        assert last_exc is not None
        raise last_exc

    def close(self) -> None:
        self._client.close()
