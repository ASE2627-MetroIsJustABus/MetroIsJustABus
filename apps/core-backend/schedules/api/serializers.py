from datetime import date
from typing import Any  # Any: DRF validated_data payload mapping

from rest_framework import serializers

from network.api.serializers import NetworkDisruptionSummarySerializer
from network.models import NetworkStatus
from schedules.models import Schedule, ScheduleVariant, TripOperationalStatus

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


class StaffStopTimeInputSerializer(serializers.Serializer):  # type: ignore[type-arg]
    patternStopId = serializers.UUIDField()
    arrivalOffsetMinutes = serializers.IntegerField(min_value=0)
    departureOffsetMinutes = serializers.IntegerField(min_value=0)


class StaffStopTimeResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    patternStopId = serializers.UUIDField(source="pattern_stop_id")
    position = serializers.IntegerField(source="pattern_stop.position")
    stopId = serializers.UUIDField(source="pattern_stop.stop_id")
    stopCode = serializers.CharField(source="pattern_stop.stop.code")
    stopName = serializers.CharField(source="pattern_stop.stop.name")
    arrivalOffsetMinutes = serializers.IntegerField(source="arrival_offset_minutes")
    departureOffsetMinutes = serializers.IntegerField(source="departure_offset_minutes")
    arrivalTime = serializers.CharField(source="arrival_wall_clock")
    arrivalDayOffset = serializers.IntegerField(source="arrival_day_offset")
    departureTime = serializers.CharField(source="departure_wall_clock")
    departureDayOffset = serializers.IntegerField(source="departure_day_offset")


class StaffScheduledTripQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    status = serializers.ChoiceField(choices=NetworkStatus.choices, required=False)


class StaffScheduledTripCreateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    patternId = serializers.UUIDField()
    publicIdentifier = serializers.CharField(max_length=64)
    startTime = serializers.TimeField()
    stopTimes = StaffStopTimeInputSerializer(many=True, min_length=1)

    def validate_publicIdentifier(self, value: str) -> str:
        return _validate_non_blank(value, "Trip publicIdentifier")


class StaffScheduledTripUpdateRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    patternId = serializers.UUIDField(required=False)
    publicIdentifier = serializers.CharField(max_length=64, required=False)
    startTime = serializers.TimeField(required=False)
    stopTimes = StaffStopTimeInputSerializer(many=True, min_length=1, required=False)
    status = serializers.ChoiceField(choices=NetworkStatus.choices, required=False)

    def validate_publicIdentifier(self, value: str) -> str:
        return _validate_non_blank(value, "Trip publicIdentifier")

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class StaffScheduledTripResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    variantId = serializers.UUIDField(source="variant_id")
    patternId = serializers.UUIDField(source="pattern_id")
    directionLabel = serializers.CharField(source="pattern.direction_label")
    publicIdentifier = serializers.CharField(source="public_identifier")
    startTime = serializers.TimeField(source="start_time")
    status = serializers.ChoiceField(choices=NetworkStatus.choices)
    version = serializers.IntegerField()
    stopTimes = StaffStopTimeResponseSerializer(source="stop_times", many=True)
    createdAt = serializers.DateTimeField(source="created_at")
    updatedAt = serializers.DateTimeField(source="updated_at")


class StaffScheduleVariantSummaryResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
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
    trips = StaffScheduledTripResponseSerializer(many=True)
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


class ServiceDateQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    """Validate optional serviceDate and inclusive local time-window query bounds (FR-006, FR-007)."""

    serviceDate = serializers.DateField(required=False)
    fromTime = serializers.TimeField(required=False)
    toTime = serializers.TimeField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Reject time windows whose lower bound exceeds their upper bound."""
        from_time = attrs.get("fromTime")
        to_time = attrs.get("toTime")
        if from_time is not None and to_time is not None and from_time > to_time:
            raise serializers.ValidationError({"toTime": ["toTime must not be earlier than fromTime."]})
        return attrs


class _StopTimingResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    arrivalTime = serializers.CharField()
    arrivalDayOffset = serializers.IntegerField()
    departureTime = serializers.CharField()
    departureDayOffset = serializers.IntegerField()
    scheduledArrivalAt = serializers.DateTimeField()
    scheduledDepartureAt = serializers.DateTimeField()
    expectedArrivalTime = serializers.CharField(allow_null=True)
    expectedArrivalDayOffset = serializers.IntegerField(allow_null=True)
    expectedDepartureTime = serializers.CharField(allow_null=True)
    expectedDepartureDayOffset = serializers.IntegerField(allow_null=True)
    expectedArrivalAt = serializers.DateTimeField(allow_null=True)
    expectedDepartureAt = serializers.DateTimeField(allow_null=True)


class LineScheduleStopTimeResponseSerializer(_StopTimingResponseSerializer):
    id = serializers.UUIDField()
    patternStopId = serializers.UUIDField()
    position = serializers.IntegerField()
    stopId = serializers.UUIDField()
    stopCode = serializers.CharField()
    stopName = serializers.CharField()
    arrivalOffsetMinutes = serializers.IntegerField()
    departureOffsetMinutes = serializers.IntegerField()


class LineScheduleTripResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    id = serializers.UUIDField()
    publicIdentifier = serializers.CharField()
    patternId = serializers.UUIDField()
    directionLabel = serializers.CharField()
    startTime = serializers.CharField()
    operationalStatus = serializers.ChoiceField(choices=TripOperationalStatus.choices)
    delayMinutes = serializers.IntegerField(allow_null=True)
    disruptions = NetworkDisruptionSummarySerializer(many=True)
    stopTimes = LineScheduleStopTimeResponseSerializer(many=True)


class TripDetailQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField(required=False, help_text="Service date (YYYY-MM-DD); today when omitted.")


class TripDetailResponseSerializer(LineScheduleTripResponseSerializer):
    """One scheduled trip on a service date (FR-009): the line schedule's trip plus its line and date."""

    serviceDate = serializers.DateField()
    lineId = serializers.UUIDField()
    lineCode = serializers.CharField()
    lineName = serializers.CharField()
    variantCode = serializers.CharField()


class LineScheduleResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    lineId = serializers.UUIDField()
    lineCode = serializers.CharField()
    lineName = serializers.CharField()
    serviceDate = serializers.DateField()
    disruptions = NetworkDisruptionSummarySerializer(many=True)
    schedule = StaffScheduleSummaryResponseSerializer(allow_null=True)
    variant = StaffScheduleVariantSummaryResponseSerializer(allow_null=True)
    trips = LineScheduleTripResponseSerializer(many=True)


class StopDepartureItemResponseSerializer(_StopTimingResponseSerializer):
    lineId = serializers.UUIDField()
    lineCode = serializers.CharField()
    lineName = serializers.CharField()
    scheduleId = serializers.UUIDField()
    scheduleRevision = serializers.IntegerField()
    variantId = serializers.UUIDField()
    variantCode = serializers.CharField()
    tripId = serializers.UUIDField()
    publicIdentifier = serializers.CharField()
    patternId = serializers.UUIDField()
    directionLabel = serializers.CharField()
    patternStopId = serializers.UUIDField()
    stopPosition = serializers.IntegerField()
    operationalStatus = serializers.ChoiceField(choices=TripOperationalStatus.choices)
    delayMinutes = serializers.IntegerField(allow_null=True)
    disruptions = NetworkDisruptionSummarySerializer(many=True)


class StopDeparturesResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    stopId = serializers.UUIDField()
    stopCode = serializers.CharField()
    stopName = serializers.CharField()
    serviceDate = serializers.DateField()
    disruptions = NetworkDisruptionSummarySerializer(many=True)
    departures = StopDepartureItemResponseSerializer(many=True)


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
                coerced[dst_key] = [item if isinstance(item, date) else date.fromisoformat(str(item)) for item in value]
            else:
                coerced[dst_key] = value
    return coerced
