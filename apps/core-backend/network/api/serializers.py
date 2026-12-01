from rest_framework import serializers

from network.models import NetworkStatus

# DRF serializers are not generic at runtime, hence the type-arg ignores below.


class LineResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class StopResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class OrderedStopResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    position = serializers.IntegerField()
    stopId = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class RoutePatternResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    directionLabel = serializers.CharField()
    revision = serializers.IntegerField()
    stops = OrderedStopResponseSerializer(many=True)


class LineOrderedStopsResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    lineId = serializers.UUIDField()
    lineCode = serializers.CharField()
    lineName = serializers.CharField()
    patterns = RoutePatternResponseSerializer(many=True)


def _validate_non_blank(value: str, field_label: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise serializers.ValidationError(f"{field_label} must not be blank.")
    return stripped


class StaffStopCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=200)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Stop code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Stop name")


class StaffStopUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50, required=False)
    name = serializers.CharField(max_length=200, required=False)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Stop code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Stop name")

    def validate(self, attrs: dict[str, str]) -> dict[str, str]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffStopResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=NetworkStatus.choices)
    version = serializers.IntegerField()
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")


class StaffLineCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=200)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Line code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Line name")


class StaffLineUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50, required=False)
    name = serializers.CharField(max_length=200, required=False)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Line code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Line name")

    def validate(self, attrs: dict[str, str]) -> dict[str, str]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffLineResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=NetworkStatus.choices)
    version = serializers.IntegerField()
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")


class StaffLinePatternUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    directionLabel = serializers.CharField(max_length=100)
    stopIds = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)

    def validate_directionLabel(self, value: str) -> str:
        return _validate_non_blank(value, "Direction label")
