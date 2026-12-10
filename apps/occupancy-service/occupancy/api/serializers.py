from rest_framework import serializers

from occupancy.crowding import CrowdingLevel
from occupancy.models import MAX_VEHICLE_CAPACITY, VEHICLE_TYPE_CODE_REGEX

ESTIMATION_NOTE = "Estimated from entrance boardings under A-03; alighting is not tracked."
ATTRIBUTION_CONFIDENCE_CHOICES = [
    "NONE",
    "SINGLE_CANDIDATE",
    "HISTORICAL_DEMAND_SPLIT",
    "COLD_START_EQUAL_SHARE_SPLIT",
]


class TripOccupancyQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField(required=False)
    lineId = serializers.UUIDField(required=False)


class TripOccupancyDetailQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    serviceDate = serializers.DateField(required=True)


class TripOccupancyEstimateResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    tripId = serializers.UUIDField(source="trip_id")
    lineId = serializers.UUIDField(source="line_id", allow_null=True)
    lineCode = serializers.CharField(source="line_code", allow_blank=True)
    serviceDate = serializers.DateField(source="service_date", allow_null=True)
    publicIdentifier = serializers.CharField(source="public_identifier", allow_blank=True)
    vehicleTypeCode = serializers.CharField(source="vehicle_type_code", allow_null=True)
    operationalStatus = serializers.CharField(source="operational_status", allow_null=True)
    capacity = serializers.IntegerField(allow_null=True)
    capacitySource = serializers.CharField(source="capacity_source", allow_null=True)
    estimatedBoardings = serializers.FloatField(source="estimated_boardings", allow_null=True)
    estimatedAvailableCapacity = serializers.IntegerField(
        source="estimated_available_capacity",
        allow_null=True,
    )
    completeness = serializers.ChoiceField(choices=["COMPLETE", "UNKNOWN_CAPACITY", "NO_BOARDING_DATA", "STALE"])
    isEstimated = serializers.BooleanField(source="is_estimated")
    alightingTracked = serializers.BooleanField(source="alighting_tracked")
    estimationNote = serializers.SerializerMethodField()
    allocationModes = serializers.ListField(source="allocation_modes", child=serializers.CharField())
    directAttributionCount = serializers.IntegerField(source="direct_attribution_count")
    splitAttributionCount = serializers.IntegerField(source="split_attribution_count")
    attributionConfidence = serializers.ChoiceField(
        source="attribution_confidence",
        choices=ATTRIBUTION_CONFIDENCE_CHOICES,
    )
    asOf = serializers.DateTimeField(source="as_of")
    ruleVersion = serializers.CharField(source="rule_version")
    version = serializers.IntegerField()

    def get_estimationNote(self, obj: object) -> str:
        return ESTIMATION_NOTE


class VehicleTypeCodePathSerializer(serializers.Serializer):  # type: ignore[type-arg]
    vehicleTypeCode = serializers.RegexField(
        regex=VEHICLE_TYPE_CODE_REGEX,
        min_length=1,
        max_length=64,
        trim_whitespace=True,
    )


class StrictIntegerField(serializers.IntegerField):
    """Integer field rejecting coerced strings, floats, and booleans (FR-054)."""

    def to_internal_value(self, data: object) -> int:
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


class CapacityConfigurationRequestSerializer(serializers.Serializer):  # type: ignore[type-arg]
    capacity = StrictIntegerField(min_value=1, max_value=MAX_VEHICLE_CAPACITY)


class VehicleTypeCapacityResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    vehicleTypeCode = serializers.CharField(source="vehicle_type_code")
    capacity = serializers.IntegerField()
    version = serializers.IntegerField()
    updatedAt = serializers.DateTimeField(source="updated_at")


class TripCapacityResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    tripId = serializers.UUIDField(source="trip_id")
    serviceDate = serializers.DateField(source="service_date")
    capacity = serializers.IntegerField()
    source = serializers.ChoiceField(choices=["TRIP_OVERRIDE", "VEHICLE_TYPE"])
    vehicleTypeCode = serializers.CharField(source="vehicle_type_code", allow_null=True)
    version = serializers.IntegerField()
    updatedAt = serializers.DateTimeField(source="updated_at")


class UsagePeriodQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    from_ = serializers.DateTimeField(required=False)
    to = serializers.DateTimeField(required=False)
    stopId = serializers.UUIDField(required=False)
    lineId = serializers.UUIDField(required=False)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=200, default=50)

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        fields["from"] = fields.pop("from_")
        return fields

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        start = attrs.get("from")
        end = attrs.get("to")
        if isinstance(start, object) and isinstance(end, object) and start is not None and end is not None:
            from datetime import datetime

            if isinstance(start, datetime) and isinstance(end, datetime) and end < start:
                raise serializers.ValidationError("Query parameter 'to' must be on or after 'from'.")
        return attrs


class StopBoardingCountItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    stopId = serializers.UUIDField()
    boardings = serializers.IntegerField()
    attributedBoardings = serializers.IntegerField()
    unattributedBoardings = serializers.IntegerField()


class StaffStopUsageResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    isEstimated = serializers.BooleanField()
    alightingTracked = serializers.BooleanField()
    estimationNote = serializers.CharField()
    items = StopBoardingCountItemSerializer(many=True)


class BusiestTripUsageItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    tripId = serializers.UUIDField()
    lineId = serializers.UUIDField(allow_null=True)
    lineCode = serializers.CharField(allow_blank=True)
    serviceDate = serializers.DateField(allow_null=True)
    publicIdentifier = serializers.CharField(allow_blank=True)
    capacity = serializers.IntegerField(allow_null=True)
    estimatedBoardings = serializers.FloatField(allow_null=True)
    estimatedAvailableCapacity = serializers.IntegerField(allow_null=True)
    basis = serializers.ChoiceField(choices=["ALL_TIME", "PERIOD"])
    completeness = serializers.ChoiceField(choices=["COMPLETE", "UNKNOWN_CAPACITY", "NO_BOARDING_DATA", "STALE"])


class StaffTripUsageResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    isEstimated = serializers.BooleanField()
    alightingTracked = serializers.BooleanField()
    estimationNote = serializers.CharField()
    basis = serializers.ChoiceField(choices=["ALL_TIME", "PERIOD"])
    totalEntranceBoardings = serializers.IntegerField()
    attributedBoardings = serializers.IntegerField()
    unattributedBoardings = serializers.IntegerField()
    items = BusiestTripUsageItemSerializer(many=True)


class PeakHourUsageItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    hour = serializers.IntegerField(min_value=0, max_value=23)
    boardings = serializers.IntegerField()


class StaffPeakUsageResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    isEstimated = serializers.BooleanField()
    alightingTracked = serializers.BooleanField()
    estimationNote = serializers.CharField()
    operatingTimezone = serializers.CharField()
    items = PeakHourUsageItemSerializer(many=True)


def _validate_period_year_bounds(value: object, field_name: str) -> None:
    """Reject timestamps outside 1900..9998 so timezone shifts cannot overflow Python datetime bounds."""
    from datetime import datetime

    if isinstance(value, datetime) and (value.year < 1900 or value.year > 9998):
        raise serializers.ValidationError({field_name: "Timestamp year must be between 1900 and 9998."})


class StopHourlyUsageQuerySerializer(serializers.Serializer):  # type: ignore[type-arg]
    from_ = serializers.DateTimeField(required=False)
    to = serializers.DateTimeField(required=False)
    stopId = serializers.UUIDField(required=False)

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        fields["from"] = fields.pop("from_")
        return fields

    def validate(self, attrs: dict[str, object]) -> dict[str, object]:
        from datetime import datetime

        start = attrs.get("from")
        end = attrs.get("to")
        _validate_period_year_bounds(start, "from")
        _validate_period_year_bounds(end, "to")
        if isinstance(start, datetime) and isinstance(end, datetime) and end < start:
            raise serializers.ValidationError("Query parameter 'to' must be on or after 'from'.")
        return attrs


class UsagePeriodDescriptorSerializer(serializers.Serializer):  # type: ignore[type-arg]
    basis = serializers.ChoiceField(choices=["ALL_TIME", "PERIOD"])
    from_ = serializers.DateTimeField(allow_null=True)
    to = serializers.DateTimeField(allow_null=True)

    def get_fields(self) -> dict[str, serializers.Field]:  # type: ignore[type-arg]
        fields = super().get_fields()
        fields["from"] = fields.pop("from_")
        return fields


class StopHourlyBoardingTotalsSerializer(serializers.Serializer):  # type: ignore[type-arg]
    totalBoardings = serializers.IntegerField(min_value=0)
    attributedBoardings = serializers.IntegerField(min_value=0)
    unattributedBoardings = serializers.IntegerField(min_value=0)


class StopHourlyBoardingItemSerializer(serializers.Serializer):  # type: ignore[type-arg]
    stopId = serializers.UUIDField()
    hour = serializers.IntegerField(min_value=0, max_value=23)
    boardings = serializers.IntegerField(min_value=0)
    attributedBoardings = serializers.IntegerField(min_value=0)
    unattributedBoardings = serializers.IntegerField(min_value=0)


class StaffStopHourlyUsageResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    isEstimated = serializers.BooleanField()
    alightingTracked = serializers.BooleanField()
    estimationNote = serializers.CharField()
    operatingTimezone = serializers.CharField()
    grouping = serializers.ListField(child=serializers.CharField())
    period = UsagePeriodDescriptorSerializer()
    totals = StopHourlyBoardingTotalsSerializer()
    items = StopHourlyBoardingItemSerializer(many=True)


class PublicExpectedCrowdingResponseSerializer(serializers.Serializer):  # type: ignore[type-arg]
    """Allowlisted public coarse expected-crowding DTO excluding operational numbers (FR-053, A-11)."""

    tripId = serializers.UUIDField(source="trip_id")
    serviceDate = serializers.DateField(source="service_date")
    lineId = serializers.UUIDField(source="line_id", allow_null=True)
    expectedCrowding = serializers.ChoiceField(
        source="expected_crowding",
        choices=[level.value for level in CrowdingLevel],
    )
    basis = serializers.CharField()
    isHistoricalEstimate = serializers.BooleanField(source="is_historical_estimate")
    alightingTracked = serializers.BooleanField(source="alighting_tracked")
    explanation = serializers.CharField()
    computedAt = serializers.DateTimeField(source="computed_at")
