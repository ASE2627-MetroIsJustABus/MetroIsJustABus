from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from disruptions.models import Disruption
from network.models import Line, NetworkStatus, Stop

# DRF serializers are not generic at runtime, hence the type-arg ignores below.


class NetworkPeriodQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    at = serializers.DateTimeField(required=False)
    periodFrom = serializers.DateTimeField(required=False)
    periodTo = serializers.DateTimeField(required=False)


class NetworkListQuerySerializer(NetworkPeriodQuerySerializer):
    """Line and stop lists: the period filters plus a name/identifier search (FR-008)."""

    q = serializers.CharField(
        required=False,
        min_length=2,
        max_length=100,
        help_text="Search: name contains, or code starts with, this text (case-insensitive). 2-100 characters.",
    )


class NetworkDisruptionSummarySerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    type = serializers.ChoiceField(choices=Disruption.DisruptionType.choices)
    status = serializers.ChoiceField(choices=Disruption.Status.choices)
    title = serializers.CharField()
    description = serializers.CharField()
    delayMinutes = serializers.IntegerField(allow_null=True)
    effectiveFrom = serializers.CharField()
    effectiveTo = serializers.CharField(allow_null=True)


class LineResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    disruptions = serializers.SerializerMethodField()

    @extend_schema_field(NetworkDisruptionSummarySerializer(many=True))
    def get_disruptions(self, obj: Line) -> list[dict[str, Any]]:
        mapping = self.context.get("disruptions_by_line")
        if isinstance(mapping, dict):
            return list(mapping.get(obj.id, ()))
        return []


class StopResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    disruptions = serializers.SerializerMethodField()

    @extend_schema_field(NetworkDisruptionSummarySerializer(many=True))
    def get_disruptions(self, obj: Stop) -> list[dict[str, Any]]:
        mapping = self.context.get("disruptions_by_stop")
        if isinstance(mapping, dict):
            return list(mapping.get(obj.id, ()))
        return []


class OrderedStopResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    position = serializers.IntegerField()
    stopId = serializers.UUIDField()
    patternStopId = serializers.UUIDField(help_text="Id of this stop in the stop order; used by trip stopTimes.")
    code = serializers.CharField()
    name = serializers.CharField()
    disruptions = NetworkDisruptionSummarySerializer(many=True)


class RoutePatternResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    directionLabel = serializers.CharField()
    revision = serializers.IntegerField()
    stops = OrderedStopResponseSerializer(many=True)


class LineOrderedStopsResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    lineId = serializers.UUIDField()
    lineCode = serializers.CharField()
    lineName = serializers.CharField()
    disruptions = NetworkDisruptionSummarySerializer(many=True)
    patterns = RoutePatternResponseSerializer(many=True)


class StopServingLineResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    directions = serializers.ListField(child=serializers.CharField())
    disruptions = NetworkDisruptionSummarySerializer(many=True)


class StopLinesResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    stopId = serializers.UUIDField()
    stopCode = serializers.CharField()
    stopName = serializers.CharField()
    disruptions = NetworkDisruptionSummarySerializer(many=True)
    lines = StopServingLineResponseSerializer(many=True)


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
