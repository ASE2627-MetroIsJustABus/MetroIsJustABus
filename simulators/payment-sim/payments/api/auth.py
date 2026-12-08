import hmac
from dataclasses import dataclass

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.request import Request


@dataclass(frozen=True)
class ServiceCaller:
    is_authenticated: bool = True


class ServiceTokenAuthentication(BaseAuthentication):
    """Payment trusted-group secret, not a unique caller identity or a human JWT."""

    def authenticate(self, request: Request) -> tuple[ServiceCaller, None] | None:
        header = request.headers.get("Authorization")
        if not header:
            return None
        scheme, _, token = header.partition(" ")
        expected = settings.SERVICE_TOKEN
        if (
            scheme.lower() != "bearer"
            or not token
            or not expected
            or any(c.isspace() for c in token)
            or any(c.isspace() for c in expected)
            or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
        ):
            raise AuthenticationFailed()
        return ServiceCaller(), None

    def authenticate_header(self, request: Request) -> str:
        return "Bearer"
