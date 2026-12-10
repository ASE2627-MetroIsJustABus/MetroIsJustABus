from typing import Any

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.openapi import AutoSchema
from rest_framework import serializers


class JWTAuthenticationSchema(OpenApiAuthenticationExtension):
    """Describe the existing authentication class for OpenAPI."""

    target_class = "common.auth.JWTAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema: AutoSchema) -> dict[str, str]:
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}


class ErrorDetailSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializers are untyped at runtime
    code = serializers.CharField()
    message = serializers.CharField()
    correlationId = serializers.CharField()


class ErrorResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]  # see above
    error = ErrorDetailSerializer()


class DeleteWithBodySchema(AutoSchema):
    """Documents the request body of a DELETE that needs one, such as a password confirmation (FR-023).

    drf-spectacular only documents bodies for PUT, PATCH and POST; the view still receives a JSON body on DELETE.
    """

    def _get_request_body(self, direction: str = "request") -> Any:  # Any: drf-spectacular returns untyped dicts
        method = self.method
        self.method = "POST" if method == "DELETE" else method
        try:
            return super()._get_request_body(direction)
        finally:
            self.method = method
