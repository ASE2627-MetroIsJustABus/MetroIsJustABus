"""The one outbound HTTP client: timeouts, correlation id and service token (conventions.md, Calls)."""

from typing import Any

import httpx
from django.conf import settings
from metro_common.correlation import HEADER, get_correlation_id


class ServiceHttpClient:
    def __init__(
        self,
        base_url: str,
        service_token: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._service_token = service_token
        self._client = httpx.Client(
            base_url=base_url,
            # Timeouts from settings (HTTP_*_TIMEOUT_SECONDS, NFR-012); write and pool use the read timeout.
            timeout=httpx.Timeout(settings.HTTP_READ_TIMEOUT_SECONDS, connect=settings.HTTP_CONNECT_TIMEOUT_SECONDS),
            transport=transport,
        )

    def post_json(self, path: str, *, json: dict[str, Any], headers: dict[str, str] | None = None) -> httpx.Response:
        """One attempt, no retries. Raises `httpx.HTTPError` on timeouts and connection errors."""
        request_headers = {
            "Authorization": f"Bearer {self._service_token}",
            **(headers or {}),
        }
        correlation_id = get_correlation_id()
        if correlation_id:
            request_headers[HEADER] = correlation_id
        return self._client.post(path, json=json, headers=request_headers)

    def get_json(self, path: str, *, headers: dict[str, str] | None = None) -> httpx.Response:
        request_headers = {
            "Authorization": f"Bearer {self._service_token}",
            **(headers or {}),
        }
        correlation_id = get_correlation_id()
        if correlation_id:
            request_headers[HEADER] = correlation_id
        return self._client.get(path, headers=request_headers)
