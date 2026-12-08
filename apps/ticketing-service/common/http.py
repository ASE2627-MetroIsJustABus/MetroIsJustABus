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
        if not service_token or not service_token.isascii() or any(c.isspace() for c in service_token):
            raise ValueError("A non-empty service credential is required")
        target = httpx.URL(base_url)
        if (
            target.scheme not in {"http", "https"}
            or not target.host
            or target.userinfo
            or target.query
            or target.fragment
        ):
            raise ValueError("Service destination must be an HTTP(S) URL without userinfo, query or fragment")
        self._service_token = service_token
        self._client = httpx.Client(
            base_url=base_url,
            # Timeouts from settings (HTTP_*_TIMEOUT_SECONDS, NFR-012); write and pool use the read timeout.
            timeout=httpx.Timeout(settings.HTTP_READ_TIMEOUT_SECONDS, connect=settings.HTTP_CONNECT_TIMEOUT_SECONDS),
            transport=transport,
            follow_redirects=False,
        )

    def post_json(self, path: str, *, json: dict[str, Any], headers: dict[str, str] | None = None) -> httpx.Response:
        """One attempt, no retries. Raises `httpx.HTTPError` on timeouts and connection errors."""
        relative = httpx.URL(path)
        if relative.scheme or relative.host or path.startswith(("//", "\\")):
            raise ValueError("Service requests require a relative path at the configured destination")
        if any(name.lower() == "authorization" for name in (headers or {})):
            raise ValueError("Authorization is owned by the service client")
        request_headers = {**(headers or {}), "Authorization": f"Bearer {self._service_token}"}
        correlation_id = get_correlation_id()
        if correlation_id:
            request_headers[HEADER] = correlation_id
        return self._client.post(path, json=json, headers=request_headers)
