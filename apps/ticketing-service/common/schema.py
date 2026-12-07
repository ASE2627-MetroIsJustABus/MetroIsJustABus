from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.openapi import AutoSchema
from rest_framework import serializers


class JWTAuthenticationSchema(OpenApiAuthenticationExtension):
    """Describe the existing authentication class; do not change token checks."""

    target_class = "common.auth.JWTAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema: AutoSchema) -> dict[str, str]:
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}


class ValidatorTokenAuthenticationSchema(OpenApiAuthenticationExtension):
    """Describe fixed validator device bearer token authentication (A-05, NFR-053)."""

    target_class = "common.auth.ValidatorTokenAuthentication"
    name = "validatorBearerAuth"

    def get_security_definition(self, auto_schema: AutoSchema) -> dict[str, str]:
        return {
            "type": "http",
            "scheme": "bearer",
            "description": "Validator trusted-group secret from VALIDATOR_TOKEN_FILE. Authorises validation submission only; human JWTs and payment credentials are not accepted. The shared secret does not bind an individual device to validatorId.",
        }


class ErrorDetailSerializer(serializers.Serializer):  # type: ignore[type-arg]  # DRF serializers are not generic at runtime
    code = serializers.CharField()
    message = serializers.CharField()
    correlationId = serializers.CharField()


class ErrorResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]  # see above
    error = ErrorDetailSerializer()
