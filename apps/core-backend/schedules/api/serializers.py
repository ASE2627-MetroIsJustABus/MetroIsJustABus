from datetime import date

from rest_framework import serializers

from network.models import NetworkStatus
from schedules.models import Schedule, ScheduleVariant

# DRF serializers are not generic at runtime, hence the type-arg ignores below.


def _validate_non_blank(value: str, field_label: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise serializers.ValidationError(f"{field_label} must not be blank.")
    return stripped


class StaffHolidayQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    status = serializers.ChoiceField(choices=NetworkStatus.choices, required=False)


class StaffHolidayCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField()
    name = serializers.CharField(max_length=120)

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Holiday name")


class StaffHolidayUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField(required=False)
    name = serializers.CharField(max_length=120, required=False)

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Holiday name")

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffHolidayResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    serviceDate = serializers.DateField(source="service_date")
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=NetworkStatus.choices)
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")


class StaffScheduleVariantInputSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=120)
    conditionType = serializers.ChoiceField(choices=ScheduleVariant.ConditionType.choices)
    weekdays = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=7),
        required=False,
    )
    holidayDates = serializers.ListField(
        child=serializers.DateField(),
        required=False,
    )
    startDate = serializers.DateField(required=False, allow_null=True)
    endDate = serializers.DateField(required=False, allow_null=True)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Variant code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Variant name")


class StaffScheduleVariantUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    code = serializers.CharField(max_length=50, required=False)
    name = serializers.CharField(max_length=120, required=False)
    conditionType = serializers.ChoiceField(choices=ScheduleVariant.ConditionType.choices, required=False)
    weekdays = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=7),
        required=False,
    )
    holidayDates = serializers.ListField(
        child=serializers.DateField(),
        required=False,
    )
    startDate = serializers.DateField(required=False, allow_null=True)
    endDate = serializers.DateField(required=False, allow_null=True)
    status = serializers.ChoiceField(choices=NetworkStatus.choices, required=False)

    def validate_code(self, value: str) -> str:
        return _validate_non_blank(value, "Variant code")

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Variant name")

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffScheduleVariantResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    conditionType = serializers.ChoiceField(source="condition_type", choices=ScheduleVariant.ConditionType.choices)
    status = serializers.ChoiceField(choices=NetworkStatus.choices)
    weekdays = serializers.ListField(child=serializers.IntegerField())
    holidayDates = serializers.ListField(source="holiday_dates", child=serializers.CharField())
    startDate = serializers.DateField(source="start_date", allow_null=True)
    endDate = serializers.DateField(source="end_date", allow_null=True)
    version = serializers.IntegerField()
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")


class StaffScheduleQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    lineId = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=Schedule.Status.choices, required=False)


class StaffScheduleCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    lineId = serializers.UUIDField()
    name = serializers.CharField(max_length=160)
    validFrom = serializers.DateField(required=False, allow_null=True)
    validTo = serializers.DateField(required=False, allow_null=True)
    variants = StaffScheduleVariantInputSerializer(many=True, required=False)

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Schedule name")


class StaffScheduleUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    name = serializers.CharField(max_length=160, required=False)
    validFrom = serializers.DateField(required=False, allow_null=True)
    validTo = serializers.DateField(required=False, allow_null=True)

    def validate_name(self, value: str) -> str:
        return _validate_non_blank(value, "Schedule name")

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffSchedulePublishRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    supersedeExisting = serializers.BooleanField(required=False, default=False)


class StaffScheduleResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    lineId = serializers.UUIDField(source="line_id")
    lineCode = serializers.CharField(source="line.code")
    name = serializers.CharField()
    revision = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Schedule.Status.choices)
    validFrom = serializers.DateField(source="valid_from", allow_null=True)
    validTo = serializers.DateField(source="valid_to", allow_null=True)
    publishedAt = serializers.DateTimeField(source="published_at", allow_null=True)
    retiredAt = serializers.DateTimeField(source="retired_at", allow_null=True)
    version = serializers.IntegerField()
    variants = StaffScheduleVariantResponseSerializer(many=True)
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")


class StaffScheduleSummaryResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    lineId = serializers.UUIDField(source="line_id")
    name = serializers.CharField()
    revision = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Schedule.Status.choices)
    validFrom = serializers.DateField(source="valid_from", allow_null=True)
    validTo = serializers.DateField(source="valid_to", allow_null=True)
    version = serializers.IntegerField()


class StaffScheduleResolutionQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField(required=False)


class StaffScheduleResolutionResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    lineId = serializers.UUIDField()
    lineCode = serializers.CharField()
    serviceDate = serializers.DateField()
    schedule = StaffScheduleSummaryResponseSerializer(allow_null=True)
    variant = StaffScheduleVariantResponseSerializer(allow_null=True)


def coerce_variant_fields(data: dict[str, object]) -> dict[str, object]:
    """Map camelCase API input keys to schedules.services field names."""
    mapping = {
        "code": "code",
        "name": "name",
        "conditionType": "condition_type",
        "weekdays": "weekdays",
        "holidayDates": "holiday_dates",
        "startDate": "start_date",
        "endDate": "end_date",
        "status": "status",
    }
    coerced: dict[str, object] = {}
    for src_key, dst_key in mapping.items():
        if src_key in data:
            value = data[src_key]
            if src_key == "holidayDates" and isinstance(value, list):
                coerced[dst_key] = [
                    item if isinstance(item, date) else date.fromisoformat(str(item)) for item in value
                ]
            else:
                coerced[dst_key] = value
    return coerced
