from typing import Any

from rest_framework import serializers

# DRF serializers are not generic at runtime, hence the type-arg ignores below.


class TicketTypeResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    priceCents = serializers.IntegerField(source="price_cents")
    currency = serializers.CharField()


def _validate_non_blank(value: str, field_label: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise serializers.ValidationError(f"{field_label} must not be blank.")
    return stripped


class StaffTicketTypeCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=200)
    description = serializers.CharField()
    priceCents = serializers.IntegerField(min_value=0)
    currency = serializers.RegexField(regex=r"^[A-Z]{3}$", required=False)
    terms = serializers.JSONField(required=False)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Name")

    def validate_description(self, value: str) -> str:
        return _validate_non_blank(value, "Description")


class StaffTicketTypeUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    name = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False)
    priceCents = serializers.IntegerField(min_value=0, required=False)
    currency = serializers.RegexField(regex=r"^[A-Z]{3}$", required=False)
    terms = serializers.JSONField(required=False)

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Name")

    def validate_description(self, value: str) -> str:
        return _validate_non_blank(value, "Description")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffTicketTypeResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    priceCents = serializers.IntegerField(source="price_cents")
    currency = serializers.CharField()
    terms = serializers.JSONField()
    status = serializers.ChoiceField(choices=["ACTIVE", "RETIRED"])
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")
