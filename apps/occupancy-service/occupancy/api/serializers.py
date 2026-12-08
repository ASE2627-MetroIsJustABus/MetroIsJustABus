from rest_framework import serializers

from occupancy.models import MAX_VEHICLE_CAPACITY, VEHICLE_TYPE_CODE_REGEX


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
    asOf = serializers.DateTimeField(source="as_of")
    ruleVersion = serializers.CharField(source="rule_version")
    version = serializers.IntegerField()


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
