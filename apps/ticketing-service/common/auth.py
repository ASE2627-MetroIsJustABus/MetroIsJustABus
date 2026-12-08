"""Verification of tokens issued by core-backend.

Assumption (purchase design §10): the JWT carries `sub` (user UUID) and `role`. Not yet confirmed
against core-backend. The public key comes from a file; fetching JWKS with a cache (N-13, OQ-06)
is not implemented.
"""

import hmac
import uuid
from dataclasses import dataclass
from typing import Any

import jwt
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.request import Request


@dataclass(frozen=True)
class AuthenticatedUser:
    """Authenticated human user decoded from a core-backend JWT."""

    id: uuid.UUID
    role: str
    is_authenticated: bool = True


@dataclass(frozen=True)
class AuthenticatedValidatorDevice:
    """Authenticated fixed validator device or simulator (A-05, NFR-053)."""

    role: str = "validator"
    is_authenticated: bool = True


def extract_bearer_token(request: Request) -> str | None:
    """Extract the Bearer token from the Authorization header, or None if absent."""
    header = request.headers.get("Authorization")
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AuthenticationFailed()
    return token


class JWTAuthentication(BaseAuthentication):
    """Authenticate human callers using RS256 JWTs issued by core-backend."""

    def authenticate(self, request: Request) -> tuple[AuthenticatedUser, dict[str, Any]] | None:
        token = extract_bearer_token(request)
        if token is None:
            return None
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=settings.JWT_PUBLIC_KEY,
                algorithms=["RS256"],
                issuer=settings.JWT_ISSUER,
                options={"require": ["sub", "exp"], "verify_iss": settings.JWT_ISSUER is not None},
            )
            user = AuthenticatedUser(id=uuid.UUID(str(claims["sub"])), role=str(claims.get("role", "")))
        except (jwt.PyJWTError, ValueError) as exc:
            raise AuthenticationFailed() from exc
        return user, claims

    def authenticate_header(self, request: Request) -> str:
        return "Bearer"


class ValidatorTokenAuthentication(BaseAuthentication):
    """Authenticate fixed validator devices using a shared service bearer token (NFR-053)."""

    def authenticate(self, request: Request) -> tuple[AuthenticatedValidatorDevice, None] | None:
        token = extract_bearer_token(request)
        if token is None:
            return None
        expected = getattr(settings, "VALIDATOR_TOKEN", "")
        if (
            not expected
            or any(c.isspace() for c in token)
            or any(c.isspace() for c in expected)
            or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
        ):
            raise AuthenticationFailed()
        return AuthenticatedValidatorDevice(), None

    def authenticate_header(self, request: Request) -> str:
        return "Bearer"
